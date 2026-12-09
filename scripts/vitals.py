#!/usr/bin/env python3
"""Warp vitals: the compiler's weight per landing and the test pass rates over time, one page.

scripts/vitals.py [since] [out.html]  (defaults: 2026-10-29, the start of self-hosting; data/vitals/vitals.html)
Weight: lines of code after every commit of origin/main, each by what it changed itself (a merge: its resolution),
the core without extensions and the extensions apart. Tests: every committed version of each results file (TIERS),
its pass count read from its summary or its status lines. Build time: the CPU seconds and peak memory of each
landing's compiler builds, read from the build records in the store (STORE). All of it is reconstructed (seconds) into scripts/vitals.html. The nightly run
(scripts/integrate/nightly.sh) calls it; a Claude session (the Integrator after a landing) republishes the page to its
artifact URL, https://claude.ai/code/artifact/b988ec61-123d-4e97-833b-0dd2342cac4c.
"""
import collections, datetime, glob, json, os, re, subprocess, sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARGUMENTS = [a for a in sys.argv[1:] if not a.startswith("--")]
SINCE = ARGUMENTS[0] if ARGUMENTS else "2026-10-29"
OUT = ARGUMENTS[1] if len(ARGUMENTS) > 1 else os.path.join(REPO, "data/vitals/vitals.html")
TEMPLATE = os.path.join(REPO, "scripts/vitals.html")
SNAPSHOT_EVERY = datetime.timedelta(minutes=25)  # a board snapshot each vitals round (every 30 min, user 2026-11-30)
CODE_SUFFIXES = (".warp", ".c", ".h", ".js", ".sh", ".py")
CORE_GROUPS = [("parsing", ["core/parsing"]), ("passes", ["core/passes"]),
               ("analysis", ["core/analysis", "core/commands", "core/(top)"]), ("emitter", ["core/emitter"]),
               ("runtime", ["core/runtime"]), ("native", ["core/native"])]
EXTENSIONS = "extensions"  # extensions/; extensions/ and lib/sugar/ before it moved there
TIERS = [("native pairs and is! lines", "test/results.txt"),
         ("samples, native", "test/samples.txt"), ("samples, playground", "test/samples-web.txt"),
         ("tests, playground", "test/tests-web.txt")]
SUMMARY = re.compile(r"(\d+) of (\d+) failed")
RUN_MINUTES = re.compile(r" in (\d+) min$")  # a run's duration, which scripts/full-suite.sh ends its commit subject with
HEADER = re.compile(r"^# \S+ \S+ \S+ (\d+)/(\d+)")
STATUS = re.compile(r"^(ok|SRV|ran|✓|FAIL|✗|BOTH|PAGE|EXP|NONE|WIN|DIFF|TIME|ERR)\s")
PASSING = ("ok", "SRV", "ran", "✓")  # ran: a sample without an expected output that ran without error
GITHUB_REPO = "pannous/warp"
BOARD_CARD = "https://github.com/users/pannous/projects/1?pane=issue&itemId=%s"
RECENTLY_DONE = 8
FLIPS_SHOWN = 8  # named tests per lane that started or stopped passing
CARD_SNAPSHOTS = os.path.join(REPO, "data/vitals/cards.jsonl")  # one line per snapshot of the board's columns
# each commit's change against its first parent per component, kept between runs (a commit never changes): diffing
# main's 4000 merges again took 27 s a run (card vitals-py-slow)
CHANGES_CACHE = os.path.join(REPO, "data/vitals/changes.json")
BUILD_TIMES_SINCE = "2026-11-06"  # rebuild seconds before this date are outliers of the old build steps (user 11-12)
STORE = "/Volumes/Build/compilers"  # build records (notes/compiler_rebuilds.md)
# (name, record, whether one compiler, the seed, runs many of them: its first run is cold; warp-self's compiler is the
# record's own warp.wasm, run once, so its records are alike)
BUILDS = [("warp.wasm, built by the seed", "warp.record", True),
          ("self-compile: warp.wasm compiles itself", "warp-self.record", False)]
HELLO = "test/gate/hello.warp"  # scripts/lib/platform.sh HELLO_PROGRAM
HELLO_RUNS = 3  # the cheapest of these runs counts: instructions and wall time only ever gain from the machine's load
# the startup a compile shares, warp.wasm loaded and started (notes/hello_startup.md): hello minus it is the compile
STARTUP = ["version"]
INSTALLS = os.path.expanduser("~/dev/bin/warp-builds")  # each install of a main tip (after-push.sh): warp and its compilers
HELLO_SNAPSHOTS = os.path.join(REPO, "data/vitals/hello.jsonl")  # one line per measured install, kept as installs go
# measured by hand before the series began: (label, revision, 10^9 instructions, seconds)
HELLO_REFERENCES = [("1.4.1", "v1.4.1", 0.09, 0.01), ("1.5.1", "v1.5.1", 1.9, 0.22), ("1.6.1", "v1.6.1", 6.1, 0.47),
                    ("before hello-takes", "d152612c4d^1", 5.4, 0.53), ("hello-takes", "d152612c4d", 3.1, 0.22)]


def component(path):
    if not path.endswith(CODE_SUFFIXES):
        return None
    parts = path.split("/")
    if parts[0] == "extensions" or parts[0] == "core" and len(parts) > 2 and parts[1] == "extensions":
        return EXTENSIONS
    if parts[0] == "core":
        return "core/" + parts[1] if len(parts) > 2 else "core/(top)"
    if parts[0] == "lib":
        return EXTENSIONS if len(parts) > 2 and parts[1] == "sugar" else "lib"
    return parts[0] if parts[0] in ("test", "samples") else None


def git(*args):
    # errors="replace": a results file may hold a test's raw bytes (bd625bdbdb's has a lone 0x83)
    return subprocess.run(["git", "-C", REPO, *args], capture_output=True, text=True, errors="replace", check=True).stdout


# main read once: a fetch during the run must not mix two tips (KeyError in PARENTS)
TIP = git("rev-parse", "origin/main").strip()


def file_contents(commit, classify=component):
    """(path, content) of each file of <commit> that <classify> names a component of"""
    wanted = [f for f in git("ls-tree", "-r", "--name-only", commit).splitlines() if classify(f)]
    blob = subprocess.run(["git", "-C", REPO, "cat-file", "--batch"], capture_output=True, check=True,
                          input="".join(f"{commit}:{f}\n" for f in wanted).encode()).stdout
    position = 0
    for f in wanted:
        header_end = blob.index(b"\n", position)
        size = int(blob[position:header_end].split()[-1])
        yield f, blob[header_end + 1:header_end + 1 + size]
        position = header_end + 2 + size


def line_count(content):
    """as git's numstat counts them: a last line without its newline is a line"""
    return content.count(b"\n") + (not content.endswith(b"\n") and bool(content))


def file_lines(commit, classify=component):
    """(path, lines) of each file of <commit> that <classify> names a component of"""
    return ((f, line_count(content)) for f, content in file_contents(commit, classify))


def lines_at(commit, classify=component):
    totals = collections.Counter()
    for f, lines in file_lines(commit, classify):
        totals[classify(f)] += lines
    return totals


def read_snapshots(path):
    if not os.path.exists(path):
        return []
    with open(path) as kept:
        return [json.loads(line) for line in kept if line.strip()]


def append_snapshot(path, snapshot):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a") as kept:
        kept.write(json.dumps(snapshot) + "\n")


def commit_date(revision):
    return git("log", "-1", "--format=%cd", "--date=iso-strict", revision).strip()[:16].replace("T", " ")


def group_sums(counter):
    return [sum(counter.get(c, 0) for c in names) for _, names in CORE_GROUPS]


def first_parent_changes(shas):
    """Each commit's change against its first parent, per component, from one git log of them all."""
    changes, sha = {}, None
    logged = subprocess.run(["git", "-C", REPO, "log", "--no-walk=unsorted", "--stdin", "--numstat", "--no-renames",
                             "--diff-merges=first-parent", "--format=@%H"], input="\n".join(shas), capture_output=True,
                            text=True, errors="replace", check=True).stdout
    for line in logged.splitlines():
        if line.startswith("@"):
            sha = line[1:]
            changes[sha] = collections.Counter()
        elif line.count("\t") >= 2:
            added, removed, path = line.split("\t", 2)
            if added != "-" and component(path):
                changes[sha][component(path)] += int(added) - int(removed)
    return changes


def history_graph():
    """main's whole history, parents before children: each commit's parents and its ancestors as a bitset of indices."""
    order, parents, ancestors = [], {}, {}
    for line in git("rev-list", "--topo-order", "--reverse", "--parents", TIP).splitlines():
        sha, *its_parents = line.split()
        parents[sha] = its_parents
        ancestors[sha] = 1 << len(order)
        for parent in its_parents:
            ancestors[sha] |= ancestors[parent]
        order.append(sha)
    return order, parents, ancestors


def members(bits):
    while bits:
        lowest = bits & -bits
        yield ORDER[lowest.bit_length() - 1]
        bits ^= lowest


def changes_known(shas):
    """The whole changes of the commits, those not kept yet read by one git log for all of them (one call a commit took
    35 s of 105, card vitals-py-slow)"""
    missing = [sha for sha in shas if sha not in whole_changes]
    if missing:
        whole_changes.update(first_parent_changes(missing))


whole_changes = {}
if os.path.exists(CHANGES_CACHE):
    with open(CHANGES_CACHE) as kept:
        whole_changes = {sha: collections.Counter(change) for sha, change in json.load(kept).items()}


own_changes = {}
def own_change(sha):
    """What one commit changed itself, per component: a commit against its parent; a merge its whole change against its
    first parent less what the commits it brought in changed (their own changes), so only its resolution."""
    if sha not in own_changes:
        first_parent, *others = PARENTS[sha]
        brought = list(members(ANCESTORS[sha] & ~ANCESTORS[first_parent] & ~(1 << ORDER_INDEX[sha]))) if others else []
        changes_known([sha] + brought)
        change = whole_changes[sha].copy()
        for each in brought:
            change.subtract(own_change(each))
        own_changes[sha] = change
    return own_changes[sha]


ORDER, PARENTS, ANCESTORS = history_graph()
ORDER_INDEX = {sha: index for index, sha in enumerate(ORDER)}
# the commits that are no merges, as a bitset of ORDER's indices
SINGLE_PARENTED = sum(1 << index for index, sha in enumerate(ORDER) if len(PARENTS[sha]) <= 1)


# One row per commit by what it changed itself: measured against its first parent, a merge is charged with everything
# main gained since its branch forked when a worker pushes "Merge origin/main into <branch>" (the branch is its first
# parent), so the atomic commits carry their own lines and a merge only its resolution (merges resolving nothing are
# left out). Every commit since main's first-parent state before SINCE counts once, so the running totals end at the
# tip's (checked below).
base = git("rev-list", "-1", "--first-parent", "--before=" + SINCE, TIP).strip()
changes_known(git("rev-list", f"{base}..{TIP}").split())
commits = git("log", "--topo-order", "--reverse", "--format=%H\t%P\t%ad\t%s", "--date=iso-strict",
              f"{base}..{TIP}").splitlines()
totals = lines_at(base)
rows = []
for line in commits:
    sha, parents, date, subject = line.split("\t", 3)
    change = own_change(sha)
    totals.update(change)
    if len(parents.split()) > 1 and not any(change.values()):
        continue
    rows.append([date[:16].replace("T", " "), sha[:10], subject[:140], group_sums(totals) + [totals[EXTENSIONS]],
                 sum(group_sums(change)), change[EXTENSIONS], totals["lib"], totals["test"]])
tip = lines_at(TIP)
drift = sorted(name for name in set(tip) | set(totals) if tip[name] != totals[name])
if drift:
    print("vitals: atomic commits sum to other totals than main's tip (merge resolutions): " +
          ", ".join(f"{name} {totals[name]} summed, {tip[name]} at the tip" for name in drift), file=sys.stderr)

def pass_count(text):
    for line in text.splitlines()[:3] + text.splitlines()[-3:]:
        if match := SUMMARY.search(line):
            failed, total = map(int, match.groups())
            return total - failed, total
        if match := HEADER.match(line):
            return tuple(map(int, match.groups()))
    statuses = [m.group(1) for m in map(STATUS.match, text.splitlines()) if m]
    return (sum(s in PASSING for s in statuses), len(statuses)) if statuses else None


def outcomes(text):
    """Each test's name (its file without the line number or a sample's reason, and its code) and whether it passed;
    None for one that hit a time limit, which says nothing about the code on a loaded machine."""
    named = {}
    for line in text.splitlines():
        if match := STATUS.match(line):
            name = re.sub(r"^(\S+\.warp)(:\d+)?: .*", r"\1", line[match.end():].strip().split(": got ")[0])
            name = re.sub(r"(\.warp):\d+", r"\1", name)
            named[name] = None if match.group(1) == "TIME" else match.group(1) in PASSING
    return named


def latest_flips(path):
    """The tests the newest run of a lane passes and the run before failed, and the other way round."""
    runs = git("log", "-2", "--format=%H %ad", "--date=iso-strict", TIP, "--", path).splitlines()
    if len(runs) < 2:
        return None
    (new, date), (old, _) = (run.split(" ") for run in runs)
    before, after = outcomes(git("show", f"{old}:{path}")), outcomes(git("show", f"{new}:{path}"))
    if any(before.values()) or any(after.values()):
        fixed = [name for name, ok in after.items() if ok and before.get(name) is False]
        broke = [name for name, ok in after.items() if ok is False and before.get(name) is True]
    else:  # a lane listing only its failures (results-cloud.txt): a failure gone passes now, unless its test went
        fixed = [name for name in before if name not in after]
        broke = [name for name in after if name not in before]
    return [date[:16].replace("T", " "), old[:10], new[:10], fixed[:FLIPS_SHOWN], broke[:FLIPS_SHOWN], len(fixed), len(broke)]


def tier_history(path):
    points = []
    for line in git("log", "--reverse", "--format=%H %ad %s", "--date=iso-strict", "--since=" + SINCE, TIP, "--", path).splitlines():
        sha, date, subject = line.split(" ", 2)
        counts = pass_count(git("show", f"{sha}:{path}"))
        if counts and counts[1]:
            minutes = RUN_MINUTES.search(subject)
            points.append([date[:16].replace("T", " "), sha[:10], *counts, int(minutes[1]) if minutes else None])
    return points


def record_field(path, key):
    with open(path) as lines:
        return next((line.split() for line in lines if line.split()[1:2] == [key] or line.split()[:1] == [key]), None)


def landed_records(record, landed):
    """(folder, commit, build log) of each build record <record> in the store of a landed commit, the commit the record
    says it built (a build of uncommitted edits says `<sha>+dirty`, rebuild.sh built_commit, and is no landing's); the
    builds that rebake are no landing's cost"""
    for folder in glob.glob(os.path.join(STORE, "*", record)):
        try:
            commit = record_field(os.path.join(folder, "inputs.txt"), "commit")[1]
            with open(os.path.join(folder, "build.log")) as log:
                text = log.read()
        except (OSError, TypeError, IndexError):
            continue
        if commit in landed and "rebak" not in text:
            yield folder, commit, text


def step_seconds(folder):
    """{step: seconds since the build started, "end": its end} of a record's steps file (scripts/build-slot.sh), {} for
    a record from before it"""
    try:
        with open(os.path.join(folder, "steps")) as lines:
            return {name: int(seconds) for name, seconds in (line.split() for line in lines)}
    except (OSError, ValueError):
        return {}


def build_seconds(folder, text):
    """(core, libraries, everything): the wall seconds of rebuilding the compiler (the seed and optimize steps), of the
    runtime and modules steps, and of the whole build, None where the record can't tell: a build from before the steps
    file knows only its total, except a lib-only one (no seed step), whose total is the libraries"""
    total = float(record_field(os.path.join(folder, "time"), "real")[1])
    steps = step_seconds(folder)
    if "runtime" in steps and "seed" in steps:
        return steps["runtime"] - steps["seed"], total - steps["runtime"], total
    if "rebuild step seed" not in text:
        return None, total, None
    return None, None, total


def build_times(landed):
    """Each landing's [date, commit, core, libraries, everything] wall seconds of rebuilding warp.wasm, the leanest
    of the landing's records for each part"""
    leanest = {}
    for folder, commit, text in landed_records("warp.record", landed):
        try:
            parts = build_seconds(folder, text)
        except (OSError, TypeError, ValueError, IndexError):
            continue
        best = leanest.setdefault(commit, [None] * len(parts))
        leanest[commit] = [part if best[i] is None or (part is not None and part < best[i]) else best[i] for i, part in enumerate(parts)]
    return sorted([landed[commit], commit[:10], *(None if part is None else round(part, 1) for part in parts)] for commit, parts in leanest.items() if landed[commit] >= BUILD_TIMES_SINCE)


def build_history(record, by_seed, landed):
    """Each landing's instructions retired (in 10^12), peak memory and CPU seconds of building <record>, its leanest
    full build (a lib-only build reusing a stored compiler skipped: its log has no seed step; older ones say rebake), by the commit the record says it built: a build of uncommitted edits says
    `<sha>+dirty` (rebuild.sh built_commit) and is no landing's. Instructions, as CPU seconds swing with the machine's
    load and cores; <by_seed>: a seed's first build is left out, a compiler's cold first run reads ~3% more
    (notes/compiler_rebuilds.md)."""
    builds = []
    for folder, commit, text in landed_records(record, landed):
        try:
            seed = (record_field(os.path.join(folder, "inputs.txt"), "seed") or [None, None])[1]
            # only a seed build has steps; warp-self's log (warp.wasm compiling itself) has none, and the step test
            # dropped every self-compile record since b9af7cea67
            if by_seed and "rebuild step seed" not in text:
                continue
            timing = os.path.join(folder, "time")
            instructions = int(record_field(timing, "instructions")[0])
            cpu = sum(float(record_field(timing, key)[1]) for key in ("user", "sys"))
            peak = int(record_field(timing, "maximum")[0]) // 2**20
            megabytes = os.path.getsize(folder.removesuffix(".record") + ".wasm") / 1e6
            builds.append((os.path.getmtime(timing), seed, commit, instructions, peak, cpu, megabytes))
        except (OSError, TypeError, ValueError, IndexError):
            continue
    seen_seeds, leanest = set(), {}
    for _, seed, commit, instructions, peak, cpu, megabytes in sorted(builds):
        cold = by_seed and seed is not None and seed not in seen_seeds
        seen_seeds.add(seed)
        if not cold and (commit not in leanest or instructions < leanest[commit][2] * 1e12):
            leanest[commit] = [landed[commit], commit[:10], round(instructions / 1e12, 3), peak, round(cpu, 1), round(megabytes, 2)]
    return sorted(leanest.values())


def pushes_since():
    """The pushes to main since SINCE, from GitHub's activity record of the branch, newest first: each one's local hour
    and the commits it brought (main's tip before and after it). git can't tell: a branch merged with main and pushed
    fast-forward puts main's own history on its second parent."""
    pushes, url = [], f"repos/{GITHUB_REPO}/activity?ref=refs/heads/main&activity_type=push&per_page=100"
    while url:
        response = subprocess.run(["gh", "api", "-i", url], capture_output=True, text=True, check=True).stdout
        head, body = response.split("\r\n\r\n" if "\r\n\r\n" in response else "\n\n", 1)
        events = [(datetime.datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00")).astimezone()
                   .strftime("%Y-%m-%d %H"), event["before"], event["after"]) for event in json.loads(body)]
        pushes += [push for push in events if push[0] >= SINCE]
        following = re.search(r'<https://api\.github\.com/([^>]+)>; rel="next"', head)
        url = following.group(1) if following and events and min(push[0] for push in events) >= SINCE else None
    return pushes


def commits_brought(before, after):
    """How many commits of work a push brought to main: those reachable from its new tip and not from the old one, merges
    left out (a branch's "Merge origin/main into …" syncs and the landing merges were 338 of 792 in a day, 11-13); 0
    where main's history lacks either tip, a force push's lost one. Counted on the history graph in memory (one git
    rev-list a push took 42 s of 105, card vitals-py-slow)"""
    if before not in ANCESTORS or after not in ANCESTORS:
        return 0
    return (ANCESTORS[after] & ~ANCESTORS[before] & SINGLE_PARENTED).bit_count()


def hourly_pace():
    """Pushes to main and the commits they brought, per hour of the push, every hour since the first: both on one
    clock, so a commit made on a branch at 10 and landed at 16 counts at 16."""
    pushes_per_hour, commits_per_hour = collections.Counter(), collections.Counter()
    for hour, before, after in pushes_since():
        pushes_per_hour[hour] += 1
        commits_per_hour[hour] += commits_brought(before, after)
    first = datetime.datetime.strptime(min(pushes_per_hour), "%Y-%m-%d %H")
    hours = []
    while (label := first.strftime("%Y-%m-%d %H")) <= max(pushes_per_hour):
        hours.append([label, pushes_per_hour[label], commits_per_hour[label]])
        first += datetime.timedelta(hours=1)
    return hours


GRAPHQL_NODES = 100  # ids GitHub's nodes query takes at once


def board_news(cards):
    """The board's news: the RECENTLY_DONE newest Done cards and the RECENTLY_DONE newest cards not done, each [when,
    key, title, link on the board, column]; when is the move to Done, or the card's creation."""
    items = {}
    for start in range(0, len(cards), GRAPHQL_NODES):
        ids = json.dumps([card["id"] for card in cards[start:start + GRAPHQL_NODES]])
        items.update((node["id"], node) for node in json.loads(subprocess.run(
            ["gh", "api", "graphql", "-f", "query=query { nodes(ids: %s) { ... on ProjectV2Item { id databaseId "
             "createdAt } } }" % ids], capture_output=True, text=True, check=True).stdout)["data"]["nodes"] if node)
    local = lambda t: datetime.datetime.fromisoformat(t.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")
    news = lambda chosen, when: [[local(when(card)), card["key"], card["title"], BOARD_CARD % items[card["id"]]["databaseId"],
                                  card["column"]] for card in chosen]
    newest = lambda chosen, when: sorted(chosen, key=when)[-RECENTLY_DONE:][::-1]
    known = [card for card in cards if card["id"] in items]
    created = lambda card: items[card["id"]]["createdAt"]
    return {"done": news(newest([c for c in known if c["column"] == "Done"], lambda c: c["column_since"]), lambda c: c["column_since"]),
            "new": news(newest([c for c in known if c["column"] != "Done"], created), created)}


def board_columns():
    """the board's columns in order and their old names (aliases), as the todo tool names them: its one source"""
    return json.loads(subprocess.run(["todo", "columns", "--json"], capture_output=True, text=True, check=True).stdout)


def card_counts():
    """A board's cards per column, one snapshot per SNAPSHOT_EVERY kept in CARD_SNAPSHOTS (todo list costs GraphQL
    quota)."""
    snapshots = read_snapshots(CARD_SNAPSHOTS)
    now = datetime.datetime.now()
    if not snapshots or now - datetime.datetime.fromisoformat(snapshots[-1]["time"]) > SNAPSHOT_EVERY:
        listing = subprocess.run(["todo", "list", "--json"], capture_output=True, text=True, cwd=REPO)
        if listing.returncode == 0:
            cards = json.loads(listing.stdout)
            counts = collections.Counter(card["column"] for card in cards)
            snapshots.append({"time": now.isoformat(timespec="minutes"), "columns": dict(counts),
                              **board_news(cards)})
            append_snapshot(CARD_SNAPSHOTS, snapshots[-1])
        else:
            print("vitals: todo list failed, cards from the last snapshot: " + listing.stderr.strip()[-200:], file=sys.stderr)
    return snapshots


def cheapest_cost(warp, arguments, said, runs_count=HELLO_RUNS):
    """The cheapest of <runs_count> runs of `<warp> <arguments>`: 10^9 instructions retired and wall seconds, by
    /usr/bin/time -l; None when its output doesn't say `said`."""
    runs = []
    for _ in range(runs_count):
        run = subprocess.run(["/usr/bin/time", "-l", warp, *arguments], capture_output=True, text=True, cwd=REPO,
                             env={**os.environ, "WARP_WINDOW": "0"})
        instructions, seconds = re.search(r"(\d+)\s+instructions retired", run.stderr), re.search(r"([\d.]+) real", run.stderr)
        if said not in run.stdout or not instructions or not seconds:
            print(f"vitals: {warp} {' '.join(arguments)} failed: {(run.stdout + run.stderr).strip()[-200:]}", file=sys.stderr)
            return None
        runs.append((int(instructions.group(1)) / 1e9, float(seconds.group(1))))
    return min(r[0] for r in runs), min(r[1] for r in runs)


def hello_cost(warp):
    """hello compiled and run (10^9 instructions, seconds), and the compile alone: hello's instructions minus those of
    STARTUP, the same warp loading and starting warp.wasm (still holding hello's own run, ~0.01 G); None when hello
    doesn't say Hello."""
    hello, startup = cheapest_cost(warp, [HELLO], "Hello"), cheapest_cost(warp, STARTUP, "Warp")
    if not hello:
        return None
    return round(hello[0], 2), round(hello[1], 2), round(hello[0] - startup[0], 3) if startup else None


def hello_track():
    """hello's compile and run per main tip: each install in INSTALLS not measured yet is measured once (its
    compilers' commit, warp.wasm.inputs) and kept in HELLO_SNAPSHOTS; then HELLO_REFERENCES, measured by hand."""
    # a later line of a commit adds to its earlier one (the compile, measured since the series began)
    points = {}
    for point in read_snapshots(HELLO_SNAPSHOTS):
        points.setdefault(point["commit"], {}).update(point)
    measured = list(points.values())
    known = {point["commit"] for point in measured if "compile" in point}
    for folder in sorted(glob.glob(os.path.join(INSTALLS, "*"))):
        try:
            with open(os.path.join(folder, "warp.wasm.inputs")) as inputs:
                commit = re.search(r"commit=(\w+)", inputs.read()).group(1)
        except (OSError, AttributeError):
            continue
        if commit[:10] in known or not (cost := hello_cost(os.path.join(folder, "warp"))):
            continue
        known.add(commit[:10])
        point = points.setdefault(commit[:10], {"time": commit_date(commit), "commit": commit[:10]})
        if "instructions" not in point:
            point.update({"instructions": cost[0], "seconds": cost[1]})
            measured.append(point)
        point["compile"] = cost[2]
        append_snapshot(HELLO_SNAPSHOTS, point)
    series = sorted([p["time"], p["commit"], p["instructions"], p["seconds"], "", p.get("compile")] for p in measured)
    references = [[commit_date(revision), git("rev-parse", "--short=10", revision).strip(), instructions, seconds, label]
                  for label, revision, instructions, seconds in HELLO_REFERENCES]
    return {"series": series, "references": references}


landed = {line.split()[0]: line.split()[1][:16].replace("T", " ") for line in
          git("log", "--format=%H %ad", "--date=iso-strict", "--since=" + SINCE, TIP).splitlines()}
data = {"board_columns": board_columns(), "cards": card_counts(), "hello": hello_track(), "pace": hourly_pace(), "builds": [[name, record, build_history(record, by_seed, landed)] for name, record, by_seed in BUILDS], "build_times": build_times(landed), "tiers": [[name, path, tier_history(path), latest_flips(path)] for name, path in TIERS], "groups": [name for name, _ in CORE_GROUPS] + [EXTENSIONS], "base": base[:10], "rows": rows,
        "tip": git("log", "-1", "--format=%h%x09%s%x09%ad", "--date=format:%Y-%m-%d %H:%M", TIP).strip().split("\t"),
        "generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M")}
os.makedirs(os.path.dirname(OUT), exist_ok=True)
os.makedirs(os.path.dirname(CHANGES_CACHE), exist_ok=True)
with open(CHANGES_CACHE + ".new", "w") as kept:
    json.dump(whole_changes, kept, separators=(",", ":"))
os.replace(CHANGES_CACHE + ".new", CHANGES_CACHE)
with open(TEMPLATE) as template:
    filled = template.read().replace("__DATA__", json.dumps(data, separators=(",", ":")).replace("</", "<\\/"))
with open(OUT, "w") as page:
    page.write(filled)
first, last = rows[0], rows[-1]
core = lambda row: sum(row[3][:-1])
latest = "; ".join(f"{name} {points[-1][2]}/{points[-1][3]}" for name, _, points, _ in data["tiers"] if points)
builds = "; ".join(f"{record} {points[-1][2]} T instructions ({points[-1][4]} s CPU)" for _, record, points in data["builds"] if points)
print(f"{latest}; {builds}; core {core(first)} -> {core(last)}, extensions {first[3][-1]} -> {last[3][-1]}, "
      f"lib {first[6]} -> {last[6]}, test {first[7]} -> {last[7]} over {len(rows)} commits: {OUT}")
