"""A real web browser for Ladle, for sites that don't answer a plain request.

Many recipe sites only show their pages to a browser that runs their scripts. This small server keeps one Chromium open
without a screen, and gives Ladle what a page looks like once it has loaded:

    POST /open     {"url": ...}               -> {"url", "status", "html"} or {"error", "code"}
    POST /picture  {"url": ..., "page": ...}  -> the bytes of a picture, as the browser gets them
    GET  /health                              -> {"ok": true, "browser": "Chrome/..."}

It runs in a container of its own, because a browser is large and shows pages from anywhere: this one has no access to
Ladle's data, and isn't reachable from outside. It uses nothing but Python's standard library, and talks to Chromium
through a pipe, in the browser's own debugging language (https://chromedevtools.github.io/devtools-protocol/).

What it doesn't do: solve puzzles that ask whether somebody is human, or get past a paywall. When a site insists on one
of those, the answer is code "blocked" and a person has to open the page.
"""

import base64
import ipaddress
import json
import logging
import os
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

log = logging.getLogger("browser")

PORT = int(os.environ.get("PORT", "3000"))
ALLOW_PRIVATE_URLS = os.environ.get("ALLOW_PRIVATE_URLS", "").lower() in ("1", "true", "yes")
TABS = int(os.environ.get("TABS", "2"))  # pages open at the same time
RESTART_AFTER = 200  # pages, because browsers grow
LOAD_SECONDS = 25  # to get an answer and load the page
EXTRA_SECONDS = 12  # after that, for scripts to put the recipe in, or for "checking your browser" to finish
MAX_BYTES = 25_000_000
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
        super().__init__(message)
        self.code = code


# --- the way out ---------------------------------------------------------------------------------
#
# A page can send the browser anywhere, with a redirect or a script. So that it never looks at machines on the owner's
# own network, all its connections go through this small proxy, which only makes them to public addresses.


def is_public(ip):
    """Whether an IP address is on the open internet, rather than on a home network or this machine."""
    address = ipaddress.ip_address(ip.split("%")[0])
    address = getattr(address, "ipv4_mapped", None) or address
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
        self.listener = socket.create_server(("127.0.0.1", 0), backlog=128)
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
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


class Chrome:
    """One running Chromium, and the pipe to talk to it."""

    def __init__(self, proxy_port):
        program = os.environ.get("CHROME") or next(
            filter(None, map(shutil.which, ("chromium", "google-chrome", "chromium-browser"))), None
        )
        if not program:
            raise RuntimeError("Chromium isn't installed")
        self.profile = tempfile.mkdtemp(prefix="browser-")
        self.pages = 0
        self._next, self._answers, self._events = 0, {}, {}
        self._ready = threading.Condition()
        self._write_lock = threading.Lock()
        self.alive = False
        for sandbox in (True, False):  # inside Docker, Chromium's own sandbox usually isn't allowed
            self._start(program, proxy_port, sandbox)
            try:
                self.version = self.call("Browser.getVersion", timeout=20)
                break
            except Problem:
                self.stop(keep_profile=True)
        else:
            raise RuntimeError("Chromium didn't start")
        # The same browser with a window says "Chrome" here, not "HeadlessChrome".
        self.agent = self.version["userAgent"].replace("HeadlessChrome", "Chrome")
        log.info("%s started%s", self.version["product"], "" if sandbox else " without its sandbox")

    def _start(self, program, proxy_port, sandbox):
        """Start the program with a pipe at file numbers 3 and 4, which is where it expects one."""
        to_chrome_read, self._to_chrome = os.pipe()
        self._from_chrome, from_chrome_write = os.pipe()
        arguments = [
            program,
            "--headless=new",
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

    def tab(self):
        """Open an empty tab. Use it with "with", which closes it."""
        self.pages += 1
        return Tab(self)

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

    def __init__(self, chrome):
        self.chrome = chrome
        self.target = chrome.call("Target.createTarget", url="about:blank")["targetId"]
        self.session = chrome.call("Target.attachToTarget", targetId=self.target, flatten=True)["sessionId"]
        self.events = chrome._events[self.session] = []

    def __enter__(self):
        self.call("Page.enable")
        self.call("Network.enable", maxTotalBufferSize=60_000_000, maxResourceBufferSize=30_000_000)
        self.call("Network.setUserAgentOverride", userAgent=self.chrome.agent, acceptLanguage="en-US,en")
        self.call("Page.setDownloadBehavior", behavior="deny")
        return self

    def __exit__(self, *_):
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
        self.proxy = Proxy()
        self.places = threading.BoundedSemaphore(TABS)
        self.lock = threading.Lock()
        self.chrome = None
        self.busy = 0

    def _get(self):
        """The running browser. Starts one if there is none, it stopped, or it has been running for long."""
        with self.lock:
            old = self.chrome
            if old and (not old.alive or (old.pages >= RESTART_AFTER and not self.busy)):
                old.stop()
                self.chrome = None
            if not self.chrome:
                self.chrome = Chrome(self.proxy.port)
            self.busy += 1
            return self.chrome

    def _done(self):
        with self.lock:
            self.busy -= 1

    def version(self):
        """The name of the running browser."""
        chrome = self._get()
        self._done()
        return chrome.version["product"]

    def page(self, url):
        """Open a page, let its scripts run, and return what is there then."""
        with self.places:
            chrome = self._get()
            try:
                with chrome.tab() as tab:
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

    def picture(self, url, page=None):
        """The bytes of a picture, opened in the same browser and so with the same cookies as its page."""
        with self.places:
            chrome = self._get()
            try:
                with chrome.tab() as tab:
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


# --- answering Ladle -----------------------------------------------------------------------------


class Handler(BaseHTTPRequestHandler):
    """The three addresses described at the top."""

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
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        """/health"""
        if self.path != "/health":
            return self._send(404, {"error": "Not found."})
        try:
            return self._send(200, {"ok": True, "browser": self.browser.version()})
        except (Problem, RuntimeError, OSError) as e:
            return self._send(503, {"error": str(e)})

    def do_POST(self):
        """/open and /picture"""
        try:
            length = int(self.headers.get("Content-Length") or 0)
            asked = json.loads(self.rfile.read(min(length, 100_000)) or b"{}")
            url = asked["url"]
            if not isinstance(url, str) or urlsplit(url).scheme not in ("http", "https"):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            return self._send(
                400, {"error": "Send a link that starts with http:// or https://", "code": "bad_url"}
            )
        try:
            if self.path == "/open":
                return self._send(200, self.browser.page(url))
            if self.path == "/picture":
                return self._send(
                    200, self.browser.picture(url, asked.get("page")), "application/octet-stream"
                )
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
            Handler.browser.chrome.stop()


if __name__ == "__main__":
    main()
