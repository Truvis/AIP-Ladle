"""How many things Ladle does at the same time, worked out from the computer it runs on, and how often a site is asked.

Threads help where the work is waiting: for a website, for an AI service, or for the program that reads photos. They don't
make the computing itself faster, because Python computes in one thread at a time. More of them than there is time to
compute for would only make the site slow for the people who use it. So the numbers here are small, and measured.

WORKERS in the environment (see config.py) sets a number by hand. "auto", the default, is right for nearly everybody.
"""

import os
import threading
import time
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from . import config

CGROUP = Path("/sys/fs/cgroup")  # where Linux says what a container may use
MB = 1024 * 1024
MOST_PAGES = 8  # more than this gains nothing: the pages come in faster than they can be read
TURN = 0.0001  # seconds that one thread computes before another may. Python's own 0.005 makes people wait during a long job
EACH = 60 * MB  # memory that reading one page or file can take


def _limit(name):
    """The numbers in one of the files that say what this container may use. Empty when there is no limit."""
    try:
        words = (CGROUP / name).read_text("utf-8").split()
    except (OSError, UnicodeError):
        return []
    return [int(word) for word in words] if words and all(word.isdigit() for word in words) else []


def cores():
    """How many processors Ladle may use. Docker can allow fewer than the computer has."""
    found = os.process_cpu_count() or 1
    quota = _limit("cpu.max")  # microseconds of work, in so many microseconds
    return max(1, min(found, round(quota[0] / quota[1]))) if len(quota) == 2 and quota[1] else found


def memory():
    """How many bytes of memory there are for Ladle, or None when that can't be found out."""
    try:
        found = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (OSError, ValueError, AttributeError):  # not on every system
        found = None
    limit = _limit("memory.max")
    return min(limit[0], found or limit[0]) if limit else found


def _fits(number):
    """So many, or fewer if the memory is small. Half of it is left for everything else. At least one."""
    room = memory()
    return max(1, min(number, int(room / 2 / EACH)) if room else number)


def pages():
    """How many web pages are read at the same time. Most of that is waiting for the site."""
    return _fits(config.WORKERS or min(MOST_PAGES, 2 + 2 * cores()))


def files():
    """How many photos and documents are read at the same time. That is work for the processor, so one for each."""
    return min(pages(), _fits(cores()))


def questions(outside):
    """How many questions AI gets at the same time. One on your own computer is busy with the first.

    outside: whether the service is on the internet, where many are answered at once
    """
    return min(pages(), 4) if outside else 1


# --- one at a time for the computing -------------------------------------------------------------

_here = threading.local()
_turn = threading.BoundedSemaphore(1)


def in_background():
    """Say that this thread works in the background, where nobody waits for it."""
    _here.background = True


@contextmanager
def computing():
    """Around work for the processor that takes long. In the background, one thread at a time does such work.

    They would share the time of one processor anyway. But a person who opens a page then has to share it with one other
    thread, and not with eight. What a person waits for is never held up by this.
    """
    if not getattr(_here, "background", False) or getattr(_here, "computing", False):
        yield
        return
    with _turn:
        _here.computing = True
        try:
            yield
        finally:
            _here.computing = False


# --- not too often to one site -------------------------------------------------------------------


def site_of(url):
    """The name of the site in a link, without "www."."""
    try:
        return urlsplit(url if "://" in url else "https://" + url).netloc.lower().removeprefix("www.")
    except ValueError:
        return ""


class Turns:
    """Who may ask which site when. One page of a site at a time, and a pause before the next, whoever asks for it."""

    LONGEST = 300  # seconds that a site is kept for somebody who never says that it is done

    def __init__(self):
        """Every site is free."""
        self._until: dict[str, float] = {}
        self._lock = threading.Lock()

    def take(self, site):
        """Keep a site for yourself. Returns whether that worked. Call done() afterwards. Without a name it always works."""
        now = time.monotonic()
        with self._lock:
            for name in [name for name, moment in self._until.items() if moment <= now]:
                del self._until[name]
            if site in self._until:
                return False
            if site:
                self._until[site] = now + self.LONGEST
            return True

    def done(self, site, pause):
        """The page was read. Others may ask this site after so many seconds."""
        with self._lock:
            if site:
                self._until[site] = time.monotonic() + pause


turns = Turns()  # shared by everything that reads pages in the background


class Line:
    """Things that wait to be done, each for a site. take() gives the next one whose site is free."""

    def __init__(self, items):
        """items: (site, thing) pairs. Things without a site, "", don't wait for each other."""
        self._waiting: dict[str, deque] = {}
        for site, thing in items:
            self._waiting.setdefault(site, deque()).append(thing)
        self._lock = threading.Lock()

    def take(self):
        """(site, thing), or None if every site that is left has to wait. Raises IndexError when nothing is left at all."""
        with self._lock:
            if not self._waiting:
                raise IndexError("Nothing is left to do.")
            for site in list(self._waiting):
                if turns.take(site):
                    things = self._waiting.pop(site)
                    thing = things.popleft()
                    if things:
                        self._waiting[site] = things  # at the end, so that every site gets its turn
                    return site, thing
        return None


def share(work, many, stop):
    """Have several threads do the same work until it returns. The first error ends the others, and is raised here.

    work: called in each thread, with a function that says whether it is over. It should ask that before each new thing
    stop: an event that ends everything
    """
    over, errors = threading.Event(), []

    def one():
        """One of the threads."""
        in_background()
        try:
            work(lambda: over.is_set() or stop.is_set())
        except BaseException as e:  # passed on below
            errors.append(e)
            over.set()

    threads = [threading.Thread(target=one, daemon=True) for _ in range(many)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    if errors:
        raise errors[0]
