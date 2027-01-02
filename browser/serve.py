"""A real web browser for Ladle, for sites that don't answer a plain request.

Many recipe sites only show their pages to a browser that runs their scripts. This small server keeps one Chromium open
and gives Ladle what a page looks like once it has loaded. It is the ordinary program with an ordinary window, on a screen
that exists only in memory (Xvfb), because sites often turn away its "headless" form. WINDOW=off uses that form after all:

    POST /open     {"url": ...}               -> {"url", "status", "html"} or {"error", "code"}
    POST /picture  {"url": ..., "page": ...}  -> the bytes of a picture, as the browser gets them
    GET  /health                              -> {"ok": true, "browser": "Chrome/..."}

Some sites ask whether somebody is a person. Then a person can answer: they see the page in Ladle, and click and type in it.

    POST /visit       {"url", "width", "height"}   -> {"id"}: opens a page and keeps it open
    POST /visit/look  {"id"}                       -> {"picture" (JPEG as base64), "url", "title", "recipe"}
    POST /visit/do    {"id", "what": "click", "x", "y"}, {"what": "scroll", "y"}, {"what": "text", "text"},
                      {"what": "key", "key": "Enter"}, {"what": "back"} or {"what": "reload"}. For a button that has to be
                      held, or something to drag: {"what": "down", "x", "y"}, "move" and "up"
    POST /visit/take  {"id"}                       -> {"url", "html"}: the page as it is now
    POST /visit/end   {"id"}

    POST /forget      {"who"}: throw away all the cookies of a person

Every question can have "who": a name for the person it is for. Each has cookies of their own, so what one of them did on a
site, such as signing in, isn't there for the others. Those that a site wants kept are written to STATE_DIR, so that somebody
who answered a site doesn't have to do it again after a restart. Without that folder they are gone when the container stops.

It runs in a container of its own, because a browser is large and shows pages from anywhere: this one has no access to
Ladle's data, and isn't reachable from outside. It uses nothing but Python's standard library, and talks to Chromium
through a pipe, in the browser's own debugging language (https://chromedevtools.github.io/devtools-protocol/).

What it doesn't do: solve puzzles that ask whether somebody is human, hide from a site that a program is at work, or get past
a paywall. When a site insists on a person, the answer of /open is code "blocked", and a person has
to look at the page.
"""

import base64
import ipaddress
import json
import logging
import os
import re
import secrets
import select
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

log = logging.getLogger("browser")

PORT = int(os.environ.get("PORT", "3000"))
ALLOW_PRIVATE_URLS = os.environ.get("ALLOW_PRIVATE_URLS", "").lower() in ("1", "true", "yes")
WINDOW = os.environ.get("WINDOW", "on").lower() not in ("0", "off", "false", "no")
STATE_DIR = os.environ.get("STATE_DIR", "")  # where cookies are kept, or "" for nowhere


def _tabs():
    """How many pages are open at the same time: TABS if that is set, or what the processor and the memory are good for."""
    if os.environ.get("TABS", "").isdigit():
        return max(1, int(os.environ["TABS"]))
    try:  # what Docker allows this container
        room = int(Path("/sys/fs/cgroup/memory.max").read_text("utf-8"))
    except (OSError, ValueError):  # no limit, or nobody says so
        room = 2 << 30
    # The browser itself takes half a gigabyte, and each page up to 400 MB more
    return max(1, min(4, 1 + (os.cpu_count() or 1) // 2, int((room - (500 << 20)) / (400 << 20))))


TABS = _tabs()
RESTART_AFTER = 200  # pages, because browsers grow
LOAD_SECONDS = 25  # to get an answer and load the page
EXTRA_SECONDS = 12  # after that, for scripts to put the recipe in, or for "checking your browser" to finish
MAX_BYTES = 25_000_000
VISITS = 3  # pages that people are looking at, at the same time
VISIT_IDLE = 120  # seconds without a question until such a page is closed
KEYS = {"Enter": 13, "Backspace": 8, "Tab": 9, "Escape": 27, "ArrowUp": 38, "ArrowDown": 40, "ArrowLeft": 37}
KEYS |= {"ArrowRight": 39, "Delete": 46, "PageUp": 33, "PageDown": 34, "Home": 36, "End": 35}
# Fonts, films and sound take time and say nothing about a recipe.
SKIP = [
    "*.woff",
    "*.woff2",
    "*.ttf",
    "*.mp4",
    "*.webm",
    "*.m3u8",
    "*.ts",
    "*.mp3",
    "*doubleclick.net*",
    "*googlesyndication*",
]


class Problem(Exception):
    """A page couldn't be opened. The codes are those of Ladle's download.py."""

    def __init__(self, message, code):
        """message: what went wrong, in words. code: the same for the program"""
        super().__init__(message)
        self.code = code


# --- the way out ---------------------------------------------------------------------------------
#
# A page can send the browser anywhere, with a redirect or a script. So that it never looks at machines on the owner's
# own network, all its connections go through this small proxy, which only makes them to public addresses.


TRANSLATED = ipaddress.ip_network(
    "64:ff9b::/96"
)  # "64:ff9b::192.168.1.1" becomes 192.168.1.1 on some networks


def is_public(ip):
    """Whether an IP address is on the open internet, rather than on a home network or this machine."""
    address = ipaddress.ip_address(ip.split("%")[0])  # "fe80::1%eth0" carries an interface name
    if address.version == 6:  # some carry an older address inside, which is where they really lead
        inside = [address.ipv4_mapped, address.sixtofour, *(address.teredo or ())]
        if address in TRANSLATED:
            inside.append(ipaddress.ip_address(int(address) & 0xFFFFFFFF))
        if any(one and not (one.is_global and not one.is_multicast) for one in inside):
            return False
        address = address.ipv4_mapped or address
    return address.is_global and not address.is_multicast


def connect(host, port):
    """Open a connection to a public address. The address that was checked is the one that is used."""
    found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    for family, kind, protocol, _, address in found:
        if not ALLOW_PRIVATE_URLS and not is_public(address[0]):
            raise PermissionError(f"{host} is a private address")
        try:
            sock = socket.socket(family, kind, protocol)
            sock.settimeout(10)
            sock.connect(address)
            sock.settimeout(60)
            return sock
        except OSError as e:
            problem = e
            sock.close()
    raise problem if found else OSError("no address")


class Proxy:
    """Passes the browser's connections on. Understands CONNECT (https) and ordinary requests (http)."""

    def __init__(self):
        """Listen on a free port that only this computer can reach."""
        self.listener = socket.create_server(("127.0.0.1", 0), backlog=128)
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        """Give everyone who calls a thread of their own."""
        while True:
            client, _ = self.listener.accept()
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _serve(self, client):
        """One connection of the browser: read where it wants to go, connect, and pass on everything."""
        with client:
            client.settimeout(30)
            head = b""
            try:
                while b"\r\n\r\n" not in head and len(head) < 65536:
                    piece = client.recv(8192)
                    if not piece:
                        return
                    head += piece
                first, _, rest = head.partition(b"\r\n")
                method, target, version = first.decode("latin-1").split(" ", 2)
                if method == "CONNECT":
                    host, _, port = target.rpartition(":")
                    host, port, opening = host.strip("[]"), int(port), b""
                else:
                    parts = urlsplit(target)
                    host, port = parts.hostname, parts.port or 80
                    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
                    # One request for each connection keeps this simple: the next may be for another site.
                    rest = re.sub(rb"(?im)^(proxy-)?connection:[^\r\n]*\r\n", b"", rest)
                    opening = f"{method} {path} {version}\r\nConnection: close\r\n".encode("latin-1") + rest
                server = connect(host, port)
            except (OSError, ValueError) as e:
                log.info("refused: %s", e)
                try:
                    client.sendall(
                        b"HTTP/1.1 502 Not allowed\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                    )
                except OSError:
                    pass
                return
            with server:
                if opening:
                    server.sendall(opening)
                else:
                    client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                other = threading.Thread(target=self._pass_on, args=(server, client), daemon=True)
                other.start()
                self._pass_on(client, server)
                other.join(60)

    @staticmethod
    def _pass_on(source, target):
        """Copy one direction until it ends."""
        try:
            while data := source.recv(65536):
                target.sendall(data)
        except OSError:
            pass
        try:
            target.shutdown(socket.SHUT_WR)
        except OSError:
            pass


# --- the browser ---------------------------------------------------------------------------------


class Screen:
    """A screen that exists only in memory, for a browser with a window."""

    def __init__(self):
        """Start the screen that nobody sees, if there is a program for it."""
        self.name, self.process = "", None
        program = shutil.which("Xvfb") if WINDOW else None
        if not program:
            return
        read, write = os.pipe()
        self.process = subprocess.Popen(  # noqa: S603
            [
                program,
                "-displayfd",
                str(write),
                "-screen",
                "0",
                "1280x1600x24",
                "-nolisten",
                "tcp",
                "-noreset",
            ],
            pass_fds=(write,),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        os.close(write)
        if select.select([read], [], [], 30)[0]:  # it says which number it took, once it is ready
            said = b""
            # The end of the line comes separately, and it would stop if nobody were listening any more
            while not said.endswith(b"\n") and (more := os.read(read, 20)):
                said += more
            number = said.decode().strip()
            self.name = f":{number}" if number.isdigit() else ""
        os.close(read)
        if not self.name:
            log.warning("The screen didn't start, so the browser runs without a window")
            self.stop()

    @property
    def works(self):
        """Whether there is a screen now."""
        return bool(self.name and self.process and self.process.poll() is None)

    def stop(self):
        """End it."""
        if self.process:
            self.process.kill()
            self.process.wait()
            self.process = None


class Chrome:
    """One running Chromium, and the pipe to talk to it."""

    def __init__(self, proxy_port, screen=None):
        """Start Chrome. proxy_port: where the connections go through, so that they stay out of the home network"""
        program = os.environ.get("CHROME") or next(
            filter(None, map(shutil.which, ("chromium", "google-chrome", "chromium-browser"))), None
        )
        if not program:
            raise RuntimeError("Chromium isn't installed")
        self.profile = tempfile.mkdtemp(prefix="browser-")
        self.pages = 0
        self.people: dict[str, str] = {}  # who -> the browser's own name for their set of cookies
        self._next, self._answers, self._events = 0, {}, {}
        self._ready = threading.Condition()
        self._write_lock = threading.Lock()
        self.alive = False
        # Inside Docker, Chromium's own sandbox usually isn't allowed
        ways = [
            (where, sandbox)
            for where in ([screen.name, ""] if screen and screen.works else [""])
            for sandbox in (True, False)
        ]
        for display, sandbox in ways:
            self._start(program, proxy_port, sandbox, display)
            try:
                self.version = self.call("Browser.getVersion", timeout=20)
                break
            except Problem:
                self.stop(keep_profile=True)
        else:
            raise RuntimeError("Chromium didn't start")
        self.has_window = bool(display)
        # With a window it says who it is by itself. Without one it calls itself "HeadlessChrome".
        self.agent = None if display else self.version["userAgent"].replace("HeadlessChrome", "Chrome")
        log.info(
            "%s started %s a window%s",
            self.version["product"],
            "with" if display else "without",
            "" if sandbox else ", without its sandbox",
        )

    def _start(self, program, proxy_port, sandbox, display):
        """Start the program with a pipe at file numbers 3 and 4, which is where it expects one.

        display: the screen for its window, or "" to run without one
        """
        to_chrome_read, self._to_chrome = os.pipe()
        self._from_chrome, from_chrome_write = os.pipe()
        arguments = [
            program,
            *(["--ozone-platform=x11"] if display else ["--headless=new"]),
            "--remote-debugging-pipe",
            f"--user-data-dir={self.profile}",
            f"--proxy-server=http://127.0.0.1:{proxy_port}",
            "--proxy-bypass-list=<-loopback>",  # this machine's own addresses have to go through the proxy too
            "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
            "--disable-quic",
            "--disable-dev-shm-usage",
            "--disable-gpu",
            "--disable-extensions",
            "--disable-background-networking",
            "--disable-component-update",
            "--disable-sync",
            "--no-first-run",
            "--no-default-browser-check",
            "--mute-audio",
            # Windows lie on top of each other here, and a covered one would be put to sleep
            "--disable-backgrounding-occluded-windows",
            "--disable-renderer-backgrounding",
            "--disable-background-timer-throttling",
            "--window-size=1280,1600",
            "--lang=en-US",
            *([] if sandbox else ["--no-sandbox"]),
            "about:blank",
        ]

        def arrange():
            """In the new process: put the two ends at 3 and 4."""
            os.setsid()
            read, write = os.dup(to_chrome_read), os.dup(from_chrome_write)
            read, write = os.dup2(read, 63), os.dup2(write, 64)
            os.dup2(read, 3)
            os.dup2(write, 4)
            os.set_inheritable(3, True)
            os.set_inheritable(4, True)

        self.process = subprocess.Popen(  # noqa: S603
            arguments,
            preexec_fn=arrange,
            close_fds=False,
            env={**os.environ, **({"DISPLAY": display} if display else {})},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        os.close(to_chrome_read)
        os.close(from_chrome_write)
        self.alive = True
        threading.Thread(target=self._listen, args=(self._from_chrome,), daemon=True).start()

    def _listen(self, pipe):
        """Read messages from the browser: answers to calls, and events of each tab."""
        rest = b""
        while True:
            try:
                piece = os.read(pipe, 1 << 20)
            except OSError:
                piece = b""
            if not piece:
                break
            *messages, rest = (rest + piece).split(b"\0")
            with self._ready:
                for message in map(json.loads, messages):
                    if "id" in message:
                        if message["id"] in self._answers:
                            self._answers[message["id"]] = message
                    elif message.get("sessionId") in self._events:
                        self._events[message["sessionId"]].append(message)
                self._ready.notify_all()
        with self._ready:
            if pipe == self._from_chrome:
                self.alive = False
            self._ready.notify_all()

    def call(self, method, session=None, timeout=15, **params):
        """Ask the browser to do something, and wait for the answer."""
        with self._ready:
            self._next += 1
            number = self._next
            self._answers[number] = None
        message = {
            "id": number,
            "method": method,
            "params": params,
            **({"sessionId": session} if session else {}),
        }
        data, end = json.dumps(message).encode() + b"\0", time.monotonic() + timeout
        try:
            with self._write_lock:
                while data:
                    data = data[os.write(self._to_chrome, data) :]
            with self._ready:
                while self._answers[number] is None:
                    if not self.alive or not self._ready.wait(max(0, end - time.monotonic())):
                        raise Problem("The browser didn't answer.", "unreachable")
                answer = self._answers[number]
        except OSError as e:
            raise Problem("The browser stopped.", "unreachable") from e
        finally:
            with self._ready:
                self._answers.pop(number, None)
        if "error" in answer:
            raise Problem(answer["error"].get("message", "The browser refused."), "unreachable")
        return answer["result"]

    def tab(self, who=""):
        """Open an empty tab. Use it with "with", which closes it."""
        self.pages += 1
        return Tab(self, self.cookies_of(who) if who else None)

    def cookies_of(self, who):
        """The set of cookies of one person. There is a new, empty one the first time."""
        if who not in self.people:
            self.people[who] = self.call("Target.createBrowserContext")["browserContextId"]
        return self.people[who]

    def all_cookies(self):
        """Everybody's cookies, to give to the next browser: {who: [cookie, ...]}."""
        kept = {}
        for who, context in self.people.items():
            try:
                kept[who] = self.call("Storage.getCookies", browserContextId=context)["cookies"]
            except Problem:
                pass
        return kept

    def give_cookies(self, kept):
        """Put back what all_cookies() returned."""
        for who, cookies in kept.items():
            known = {"name", "value", "domain", "path", "secure", "httpOnly", "sameSite", "expires"}
            again = [{name: one[name] for name in known if name in one} for one in cookies]
            if again:
                self.call("Storage.setCookies", cookies=again, browserContextId=self.cookies_of(who))

    def stop(self, keep_profile=False):
        """End the browser and everything it started."""
        self.alive = False
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.process.wait()
        for pipe in (self._to_chrome, self._from_chrome):
            try:
                os.close(pipe)
            except OSError:
                pass
        if not keep_profile:
            shutil.rmtree(self.profile, ignore_errors=True)


# Runs in the page: whether there is a recipe, and what the page looks like if there isn't.
LOOK = r"""(() => {
  const data = [...document.querySelectorAll('script[type*="ld+json"]')].some((s) => /"Recipe"/.test(s.textContent))
  const marked = document.querySelector('[itemtype*="schema.org/Recipe"], .wprm-recipe, .tasty-recipes, .mv-create-card')
  const text = document.body ? document.body.innerText : ''
  return {
    ready: document.readyState,
    recipe: !!(data || marked),
    words: /ingredients/i.test(text),
    size: text.length,
    title: document.title,
    challenge: !!document.querySelector('#challenge-form, #challenge-running, [id^="cf-chl"], iframe[src*="challenges.cloudflare.com"], iframe[src*="captcha"], #px-captcha, #sec-if-cpt-container'),
  }
})()"""
CHALLENGE = re.compile(
    r"just a moment|attention required|access denied|are you (a )?(robot|human)|verify(ing)? (that )?you|pardon our interruption"
    r"|security check|checking your browser|one more step|403 forbidden|request blocked",
    re.I,
)


class Tab:
    """One tab of the browser."""

    def __init__(self, chrome, context=None):
        """Open an empty tab. context: a profile of its own, without the cookies of the others"""
        self.chrome = chrome
        where = {"browserContextId": context} if context else {}
        self.target = chrome.call("Target.createTarget", url="about:blank", **where)["targetId"]
        self.session = chrome.call("Target.attachToTarget", targetId=self.target, flatten=True)["sessionId"]
        self.events = chrome._events[self.session] = []

    def __enter__(self):
        """Get the tab ready to open a page."""
        self.call("Page.enable")
        self.call("Network.enable", maxTotalBufferSize=60_000_000, maxResourceBufferSize=30_000_000)
        if self.chrome.agent:
            self.call("Network.setUserAgentOverride", userAgent=self.chrome.agent, acceptLanguage="en-US,en")
        self.call("Page.setDownloadBehavior", behavior="deny")
        return self

    def __exit__(self, *_):
        """Close the tab. One that is gone already is fine."""
        self.chrome._events.pop(self.session, None)
        try:
            self.chrome.call("Target.closeTarget", targetId=self.target, timeout=5)
        except Problem:
            pass

    def call(self, method, timeout=15, **params):
        """Ask this tab to do something."""
        return self.chrome.call(method, self.session, timeout, **params)

    def run(self, script):
        """Run a script in the page and return its value. None while the page is being replaced by another."""
        try:
            return self.call("Runtime.evaluate", expression=script, returnByValue=True)["result"].get("value")
        except Problem:
            return None

    def main_answer(self):
        """What the site answered for the page itself, the last time if there were several."""
        found = None
        for event in list(self.events):
            if event["method"] == "Network.responseReceived" and event["params"].get("type") == "Document":
                if event["params"].get("frameId") == self.frame:
                    found = event["params"]
        return found

    def open(self, url, referer=None):
        """Go to a page and wait until it has loaded."""
        went = self.call(
            "Page.navigate", timeout=LOAD_SECONDS, url=url, **({"referrer": referer} if referer else {})
        )
        self.frame = went.get("frameId")
        problem = went.get("errorText", "")
        if (
            problem and "ERR_ABORTED" not in problem
        ):  # that one means a download, or that a script went elsewhere
            answer = self.main_answer()
            status = int(answer["response"]["status"]) if answer else 0
            if status in (401, 402, 403, 451):  # a refusal without a page
                raise Problem("This site refuses, even in a real browser.", "blocked")
            if status in (429, 503):
                raise Problem("This site asks us to slow down. Try again in a few minutes.", "busy")
            if status or "TUNNEL" in problem or "PROXY" in problem:
                raise Problem("The browser couldn't connect to that site.", "unreachable")
            raise Problem(
                f"The browser couldn't open that page ({problem.removeprefix('net::')}).", "unreachable"
            )


class Browser:
    """Keeps a browser running and hands out tabs, a few at a time."""

    def __init__(self):
        """Nothing is started yet: the browser starts with the first page somebody asks for."""
        self.proxy = Proxy()
        self.screen = Screen()
        self.places = threading.BoundedSemaphore(TABS)
        self.lock = threading.Lock()
        self.keeping = threading.Lock()  # one at a time writes down the cookies
        self.chrome = None
        self.busy = 0
        self.kept_at = 0  # how many pages were opened when the cookies were last written down
        self.visits: dict[str, Visit] = {}
        threading.Thread(target=self._close_idle, daemon=True).start()

    def _get(self):
        """The running browser. Starts one if there is none, it stopped, or it has been running for long."""
        with self.lock:
            old = self.chrome
            if old and (not old.alive or (old.pages >= RESTART_AFTER and not self.busy)):
                kept = old.all_cookies() if old.alive else self._kept()
                old.stop()
                self.chrome = None
                self._new(kept)
            if not self.chrome:
                self._new(self._kept())
            self.busy += 1
            return self.chrome

    def _new(self, cookies):
        """Start a browser and give it the cookies of the one before. The lock is held."""
        if WINDOW and not self.screen.works:
            self.screen.stop()
            self.screen = Screen()  # it stopped, or didn't start the last time
        self.chrome = Chrome(self.proxy.port, self.screen)
        try:
            self.chrome.give_cookies(cookies)
        except Problem as e:  # one that this version doesn't take
            log.warning("Some cookies couldn't be put back: %s", e)

    def _done(self):
        """One page less is being read."""
        with self.lock:
            self.busy -= 1

    @staticmethod
    def _kept():
        """The cookies that were written to the disk, as all_cookies() returns them."""
        try:
            kept = json.loads((Path(STATE_DIR) / "cookies.json").read_text("utf-8")) if STATE_DIR else {}
        except (OSError, ValueError):
            return {}
        return kept if isinstance(kept, dict) else {}

    def keep(self):
        """Write down the cookies that sites want kept, as any browser does. Those for one visit only aren't among them."""
        if not STATE_DIR or not self.chrome or not self.chrome.alive:
            return
        with self.keeping:
            now = time.time()
            kept = {
                who: [one for one in cookies if one.get("expires", -1) > now]
                for who, cookies in self.chrome.all_cookies().items()
            }
            place = Path(STATE_DIR) / "cookies.json"
            try:
                unfinished = place.with_suffix(".part")
                unfinished.unlink(missing_ok=True)
                with open(
                    os.open(unfinished, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8"
                ) as file:
                    json.dump(kept, file)
                unfinished.replace(place)
            except OSError as e:
                log.warning("Cookies couldn't be kept: %s", e)

    def forget(self, who):
        """Throw away everything that sites know about a person."""
        chrome = self._get()
        try:
            with self.lock:
                for visit in [one for one in self.visits.values() if one.who == who]:
                    self._end(visit)
            context = chrome.people.pop(who, None)
            if context:
                chrome.call("Target.disposeBrowserContext", browserContextId=context)
        finally:
            self._done()
        self.keep()

    def version(self):
        """The name of the running browser."""
        chrome = self._get()
        self._done()
        return chrome.version["product"]

    def page(self, url, who=""):
        """Open a page, let its scripts run, and return what is there then."""
        with self.places:
            chrome = self._get()
            try:
                with chrome.tab(who) as tab:
                    tab.call("Network.setBlockedURLs", urls=SKIP)
                    return self._read(tab, url)
            finally:
                self._done()

    @staticmethod
    def _read(tab, url):
        """Wait for a recipe to appear, or for the page to be as finished as it will get."""
        tab.open(url)
        limit, settled, seen, look = time.monotonic() + LOAD_SECONDS, None, -1, None
        while time.monotonic() < limit:
            look = tab.run(LOOK) or look
            answer = tab.main_answer()
            status = int(answer["response"]["status"]) if answer else 200
            if look:
                refused = (
                    look["challenge"] or CHALLENGE.search(look["title"]) or status in (401, 403, 429, 503)
                )
                if look["recipe"] and look["ready"] != "loading":
                    break
                if status in (404, 410) and look["ready"] == "complete":
                    break
                if look["ready"] == "complete" and settled is None:
                    settled = time.monotonic()
                    limit = min(limit + EXTRA_SECONDS, settled + EXTRA_SECONDS)
                # Nothing new for two seconds, and no "checking your browser": this is all there is.
                if settled and not refused and look["words"] and look["size"] == seen:
                    if time.monotonic() - settled > 2:
                        break
                elif settled and not refused and time.monotonic() - settled > 6:
                    break
                seen = look["size"]
            time.sleep(0.25)
        if not look:
            raise Problem("The page didn't load in the browser.", "unreachable")
        answer = tab.main_answer()
        status = int(answer["response"]["status"]) if answer else 200
        if not look["recipe"]:
            if look["challenge"] or CHALLENGE.search(look["title"]) or status in (401, 402, 403, 451):
                raise Problem("This site asks for a person, even in a real browser.", "blocked")
            if status in (404, 410):
                raise Problem("The site says that page doesn't exist.", "missing")
            if status in (429, 503):
                raise Problem("This site asks us to slow down. Try again in a few minutes.", "busy")
        html = tab.run("document.documentElement.outerHTML") or ""
        if len(html) > MAX_BYTES:
            raise Problem("That page is too large to import.", "too_large")
        return {"url": tab.run("location.href") or url, "status": status, "html": html}

    def picture(self, url, page=None, who=""):
        """The bytes of a picture, opened in the same browser and so with the same cookies as its page."""
        with self.places:
            chrome = self._get()
            try:
                with chrome.tab(who) as tab:
                    tab.open(url, page)
                    limit = time.monotonic() + LOAD_SECONDS
                    while time.monotonic() < limit:
                        answer = tab.main_answer()
                        done = answer and any(
                            event["method"] == "Network.loadingFinished"
                            and event["params"]["requestId"] == answer["requestId"]
                            for event in list(tab.events)
                        )
                        if done:
                            if not 200 <= answer["response"]["status"] < 300:
                                raise Problem("The site refused that picture.", "blocked")
                            if not answer["response"]["mimeType"].startswith("image/"):
                                raise Problem("That isn't a picture.", "unreadable")
                            body = tab.call("Network.getResponseBody", requestId=answer["requestId"])
                            data = body["body"]
                            return base64.b64decode(data) if body["base64Encoded"] else data.encode()
                        time.sleep(0.1)
                    raise Problem("The picture didn't load.", "unreachable")
            finally:
                self._done()

    # --- pages that a person looks at

    def visit(self, url, who, width, height):
        """Open a page for a person and keep it open. Returns its id."""
        with self.lock:
            for old in [one for one in self.visits.values() if one.who == who]:
                self._end(old)  # everybody has one at a time
            if len(self.visits) >= VISITS:
                raise Problem("Others are using the browser right now. Try again in a minute.", "busy")
        chrome = self._get()
        try:
            visit = Visit(chrome.tab(who), who, width, height)
            visit.go(url)
        except BaseException:
            self._done()
            raise
        with self.lock:
            self.visits[visit.id] = visit
        return visit.id

    def visited(self, number, who):
        """A page that somebody has open."""
        with self.lock:
            visit = self.visits.get(number)
            if not visit or visit.who != who or not visit.tab.chrome.alive:
                raise Problem("That page was closed. Open it again.", "closed")
            visit.used = time.monotonic()
            return visit

    def end(self, number, who):
        """Close a page that somebody had open."""
        with self.lock:
            visit = self.visits.get(number)
            if visit and visit.who == who:
                self._end(visit)
        self.keep()  # what the person answered counts for the next time too

    def _end(self, visit):
        """Close one. The lock is held."""
        self.visits.pop(visit.id, None)
        self.busy -= 1
        visit.tab.__exit__()

    def _close_idle(self):
        """Close the pages of people who went away without saying so."""
        rounds = 0
        while True:
            time.sleep(5)
            rounds += 1
            if rounds % 60 == 0 and self.chrome and self.chrome.pages != self.kept_at:
                self.kept_at = self.chrome.pages
                self.keep()
            with self.lock:
                for visit in list(self.visits.values()):
                    if time.monotonic() - visit.used > VISIT_IDLE or not visit.tab.chrome.alive:
                        self._end(visit)


class Visit:
    """A page that a person is looking at from Ladle, and clicks and types in."""

    def __init__(self, tab, who, width, height):
        """Show a tab to a person. tab: the one to show. who: whose it is"""
        self.id, self.who, self.used = secrets.token_urlsafe(16), who, time.monotonic()
        self.tab = tab.__enter__()
        self.is_held = False  # the mouse button
        self.width, self.height = max(300, min(int(width), 1600)), max(300, min(int(height), 1400))
        tab.call(
            "Emulation.setDeviceMetricsOverride",
            width=self.width,
            height=self.height,
            deviceScaleFactor=1,
            mobile=False,
        )

    def go(self, url):
        """Go to an address. A refusal is no problem here: the person can see what the site says."""
        try:
            self.tab.open(url)
        except Problem as e:
            if e.code not in ("blocked", "busy"):
                self.tab.__exit__()
                raise

    def look(self):
        """What the page looks like now, and whether there is a recipe in it."""
        self.tab.events.clear()  # nobody asks for those here, and they add up
        seen = self.tab.run(LOOK) or {}
        shot = self.tab.call("Page.captureScreenshot", format="jpeg", quality=60, timeout=20)
        return {
            "picture": shot["data"],
            "url": self.tab.run("location.href") or "",
            "title": seen.get("title", ""),
            "recipe": bool(seen.get("recipe")),
            "width": self.width,
            "height": self.height,
        }

    def do(self, said):
        """Pass on one thing that the person did."""
        what, call = said.get("what"), self.tab.call
        if what in ("click", "down", "move", "up"):
            x, y = (
                max(0, min(float(said.get(name) or 0), most))
                for name, most in (("x", self.width), ("y", self.height))
            )
            if what in ("click", "move"):
                held = {"button": "left", "buttons": 1} if self.is_held else {}
                call("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y, **held)
            for kind, when in (("mousePressed", "down"), ("mouseReleased", "up")):
                if what in ("click", when):
                    call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)
                    self.is_held = when == "down"
        elif what == "scroll":
            far = max(-2000, min(float(said.get("y") or 0), 2000))
            call(
                "Input.dispatchMouseEvent",
                type="mouseWheel",
                x=self.width / 2,
                y=self.height / 2,
                deltaX=0,
                deltaY=far,
            )
        elif what == "text":
            call("Input.insertText", text=str(said.get("text") or "")[:500])
        elif what == "key" and said.get("key") in KEYS:
            code = {"key": said["key"], "code": said["key"], "windowsVirtualKeyCode": KEYS[said["key"]]}
            text = {"text": "\r"} if said["key"] == "Enter" else {}
            call("Input.dispatchKeyEvent", type="keyDown", **code, **text)
            call("Input.dispatchKeyEvent", type="keyUp", **code)
        elif what == "back":
            self.tab.run("history.back()")
        elif what == "reload":
            call("Page.reload")

    def take(self):
        """The page as it is now."""
        html = self.tab.run("document.documentElement.outerHTML") or ""
        if len(html) > MAX_BYTES:
            raise Problem("That page is too large to import.", "too_large")
        return {"url": self.tab.run("location.href") or "", "html": html}


# --- answering Ladle -----------------------------------------------------------------------------


class Handler(BaseHTTPRequestHandler):
    """The addresses described at the top."""

    browser: Browser
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        """Links aren't written to the log: they say what people cook."""

    def _send(self, status, data, kind="application/json"):
        """Answer with JSON or bytes."""
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        if self.browser.chrome:
            self.send_header(
                "X-Browser", self.browser.chrome.version["product"]
            )  # Ladle's own requests follow it
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        """/health"""
        if self.path != "/health":
            return self._send(404, {"error": "Not found."})
        try:
            name = self.browser.version()
            return self._send(200, {"ok": True, "browser": name, "window": self.browser.chrome.has_window})
        except (Problem, RuntimeError, OSError) as e:
            return self._send(503, {"error": str(e)})

    def do_POST(self):
        """/open, /picture and /visit"""
        try:
            length = int(self.headers.get("Content-Length") or 0)
            asked = json.loads(self.rfile.read(min(length, 100_000)) or b"{}")
            who = str(asked.get("who") or "")[:40]
            is_known = self.path.startswith("/visit/")  # about a page that is open already
            is_forget = self.path == "/forget"
            url = who if is_forget else asked["id"] if is_known else asked["url"]
            if not isinstance(url, str) or not url:
                raise ValueError
            if not (is_known or is_forget) and urlsplit(url).scheme not in ("http", "https"):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            return self._send(
                400, {"error": "Send a link that starts with http:// or https://", "code": "bad_url"}
            )
        try:
            if self.path == "/open":
                return self._send(200, self.browser.page(url, who))
            if self.path == "/picture":
                return self._send(
                    200, self.browser.picture(url, asked.get("page"), who), "application/octet-stream"
                )
            if self.path == "/visit":
                size = (asked.get("width") or 1000, asked.get("height") or 700)
                return self._send(200, {"id": self.browser.visit(url, who, *size)})
            if is_forget:
                self.browser.forget(who)
                return self._send(200, {"ok": True})
            if self.path == "/visit/end":
                self.browser.end(url, who)
                return self._send(200, {"ok": True})
            if is_known:
                visit = self.browser.visited(url, who)
                if self.path == "/visit/look":
                    return self._send(200, visit.look())
                if self.path == "/visit/take":
                    return self._send(200, visit.take())
                if self.path == "/visit/do":
                    visit.do(asked)
                    return self._send(200, {"ok": True})
        except Problem as e:
            return self._send(422, {"error": str(e), "code": e.code})
        except (RuntimeError, OSError) as e:
            log.exception("The browser failed")
            return self._send(503, {"error": f"The browser isn't working: {e}", "code": "no_browser"})
        return self._send(404, {"error": "Not found."})


def main():
    """Start the server, and stop the browser with it."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt))  # "docker stop"
    Handler.browser = Browser()
    server = ThreadingHTTPServer(("", PORT), Handler)
    log.info("Listening on port %s", PORT)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if Handler.browser.chrome:
            Handler.browser.keep()
            Handler.browser.chrome.stop()
        Handler.browser.screen.stop()


if __name__ == "__main__":
    main()
