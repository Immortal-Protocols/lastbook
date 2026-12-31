import Foundation

// Mac test tool: when a started video is offered again (Engine/VideoResume.swift), and that "Continue watching" keeps
// only the videos the open library holds, as desktop's web/app.js canResume(), isWatched() and resumable() do, and that
// the iPad keeps progress for the newest 60 videos, as setVprog() does. Tiny fixture libraries made in a new folder for
// each run, inside build/video-resume/ (or the folder given); no real pack, simulator or device. Only that run's own
// folder is removed afterwards: nothing else in the given folder is touched.
//
//   tools/build_videoresumetest.sh && build/videoresumetest [PARENT_DIR]
//
// Each check prints PASS or FAIL. Exit 0 when every check passes, 1 otherwise.

let fm = FileManager.default

/// A new folder inside `parent` for one run, and removing it. Creating fails rather than reuse a folder that is already
/// there, so a run never deletes anything it did not make.
struct FixtureRun {
    let dir: URL
    init(in parent: URL) throws {
        try fm.createDirectory(at: parent, withIntermediateDirectories: true)
        dir = parent.appendingPathComponent("run-\(UUID().uuidString)")
        try fm.createDirectory(at: dir, withIntermediateDirectories: false)
    }
    func cleanUp() { try? fm.removeItem(at: dir) }
}

let parent = URL(fileURLWithPath: CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "build/video-resume")
let parentBefore = Set((try? fm.contentsOfDirectory(atPath: parent.path)) ?? [])
let run = try FixtureRun(in: parent)
let here = run.dir

var passed = 0, failed: [String] = []
func check(_ name: String, _ ok: Bool, _ detail: @autoclosure () -> String = "") {
    if ok { passed += 1; print("PASS  \(name)") } else { failed.append(name); print("FAIL  \(name)  — \(detail())") }
    fflush(stdout)
}

// ------------------------------------------------------------------ canResume ----
// (time, duration, expected, what)
let rules: [(Double, Double, Bool, String)] = [
    (0, 600, false, "not started"),
    (15, 600, false, "exactly 15 s in is not far enough"),
    (15.5, 600, true, "just past 15 s"),
    (300, 600, true, "halfway"),
    (579.5, 600, true, "just over 20 s left"),
    (580, 600, false, "exactly 20 s left is the end"),
    (600, 600, false, "at the end"),
    (900, 600, false, "past the stated duration"),
    (16, 30, false, "a short video has no middle to resume"),
    (16, 0, true, "duration 0 is unknown: only the 15 s rule"),
    (16, -1, true, "a negative duration is unknown"),
    (16, .nan, true, "a duration that is not a number is unknown (desktop's !dur)"),
    (16, .infinity, true, "an infinite duration is unknown"),
    (10, 0, false, "unknown duration still needs 15 s"),
    (-30, 600, false, "a negative time"),
    (.nan, 600, false, "a time that is not a number"),
    (.infinity, 600, false, "an infinite time"),
    (.infinity, 0, false, "an infinite time with an unknown duration"),
]
for (t, d, want, what) in rules {
    let got = VideoResume.canResume(at: t, duration: d)
    check("canResume t=\(t) d=\(d): \(what)", got == want, "got \(got), want \(want)")
}

// ------------------------------------------------------------------ isWatched and offers ----
// (time, duration, watched, offered again, what)
let watchedRules: [(Double, Double, Bool, Bool, String)] = [
    (3420, 3600, true, false, "a 60-minute video left at 57:00 is watched, though 3 minutes are left"),
    (3240, 3600, true, false, "exactly 90% is watched"),
    (3239.5, 3600, false, true, "just under 90% is offered"),
    (1800, 3600, false, true, "halfway is offered"),
    (3600, 3600, true, false, "at the end"),
    (3700, 3600, true, false, "past the stated duration"),
    (10, 3600, false, false, "barely started: not watched, and not far enough in to offer"),
    (0, 3600, false, false, "not started"),
    (85, 100, false, false, "a short video near its end: under 90%, but 20 s or less left"),
    (90, 0, false, true, "duration 0 is unknown: never counted as watched"),
    (90, -1, false, true, "a negative duration is unknown"),
    (90, .nan, false, true, "a duration that is not a number is unknown"),
    (90, .infinity, false, true, "an infinite duration is unknown"),
    (-30, 3600, false, false, "a negative time"),
    (.nan, 3600, false, false, "a time that is not a number"),
    (.infinity, 3600, false, false, "an infinite time"),
]
for (t, d, watched, offered, what) in watchedRules {
    let w = VideoResume.isWatched(at: t, duration: d), o = VideoResume.offers(at: t, duration: d)
    check("isWatched t=\(t) d=\(d): \(what)", w == watched, "got \(w), want \(watched)")
    check("offers t=\(t) d=\(d): \(what)", o == offered, "got \(o), want \(offered)")
}

// ------------------------------------------------------------------ the length a saved place is judged by ----
// (catalog length, saved length, expected, what)
let lengths: [(Double?, Double, Double, String)] = [
    (600, 0, 600, "the catalog's length when nothing was saved"),
    (600, 1200, 600, "the catalog's length wins when the two differ"),
    (nil, 600, 600, "not in the catalog: the saved length"),
    (0, 600, 600, "catalog length 0 is unknown: the saved length"),
    (-1, 600, 600, "a negative catalog length is unknown"),
    (.nan, 600, 600, "a catalog length that is not a number is unknown"),
    (.infinity, 600, 600, "an infinite catalog length is unknown"),
    (0, 0, 0, "both unknown"),
]
for (c, s, want, what) in lengths {
    let got = VideoResume.duration(catalog: c, saved: s)
    check("duration catalog=\(c.map { "\($0)" } ?? "none") saved=\(s): \(what)", got == want, "got \(got), want \(want)")
}

// The one call Continue watching and the Resume offer both make. (catalog length, time, saved length, offered, what)
let calls: [(Double?, Double, Double, Bool, String)] = [
    (600, 555, 0, false, "10 min, left at 9:15, saved length 0: watched, so neither screen offers it"),
    (600, 300, 0, true, "10 min, left at 5:00, saved length 0: offered"),
    (600, 555, 1200, false, "catalog 10 min, saved 20 min, left at 9:15: judged by the catalog, watched"),
    (1200, 555, 600, true, "catalog 20 min, saved 10 min, left at 9:15: judged by the catalog, offered"),
    (nil, 555, 600, false, "not in the catalog, saved 10 min, left at 9:15: watched"),
    (nil, 555, 0, true, "no length anywhere: only the 15 s rule"),
    (600, 15, 0, false, "still needs more than 15 s"),
    (600, 16, 0, true, "just past 15 s"),
    (60, 41, 0, false, "20 s or less left, from the catalog's length"),
]
for (c, t, s, want, what) in calls {
    let got = VideoResume.offers("v", at: t, saved: s, catalog: { _ in c })
    check("offers saved place: \(what)", got == want, "got \(got), want \(want)")
}

// ------------------------------------------------------------------ the length to save with a place ----
// (catalog, player, saved before, expected, what)
let saveRules: [(Double?, Double?, Double?, Double, String)] = [
    (600, 590, 500, 600, "the catalog's length comes first"),
    (0, 590, 500, 590, "no catalog length: the player's"),
    (nil, 590, nil, 590, "the first save takes the player's"),
    (0, nil, 500, 500, "the player is gone (the video failed): the length saved before is kept"),
    (0, .nan, 500, 500, "the player doesn't know yet: the length saved before is kept"),
    (0, .infinity, 500, 500, "an infinite player length: the length saved before is kept"),
    (0, 0, 500, 500, "a player length of 0: the length saved before is kept"),
    (600, nil, 500, 600, "the player is gone: the catalog's length still comes first"),
    (0, nil, nil, 0, "no length anywhere"),
    (0, nil, .nan, 0, "a saved length that is not a number is not kept"),
    (0, nil, -5, 0, "a negative saved length is not kept"),
]
for (c, p, previous, want, what) in saveRules {
    let got = VideoResume.lengthToSave(catalog: c, player: p, previous: previous)
    check("lengthToSave: \(what)", got == want, "got \(got), want \(want)")
}

// ------------------------------------------------------------------ held, with a given check ----
let some: Set<String> = ["b", "d"]
check("held keeps order and drops what the check refuses", VideoResume.held(["d", "a", "b", "c"], holds: some.contains) == ["d", "b"])
check("held of nothing is nothing", VideoResume.held([], holds: { _ in true }).isEmpty)
check("held with no video held is empty", VideoResume.held(["a", "b"], holds: { _ in false }).isEmpty)
check("held keeps repeated ids as given", VideoResume.held(["b", "b"], holds: some.contains) == ["b", "b"])

// ------------------------------------------------------------------ held, against the open library's catalog ----
/// A LastbookData folder whose catalog lists these video ids, and optional video-exclusions.json.
func library(_ name: String, videos: [String], excluded: [String] = [], durations: [String: Double] = [:]) throws -> URL {
    let root = here.appendingPathComponent(name).appendingPathComponent("LastbookData")
    let lib = root.appendingPathComponent("library-data")
    try fm.createDirectory(at: lib, withIntermediateDirectories: true)
    let recs: [[String: Any]] = videos.map { id in
        var r: [String: Any] = ["id": id, "kind": "video", "path": "videos/\(id).mp4", "title": "Video \(id)"]
        if let d = durations[id] { r["duration"] = d }
        return r
    }
    try JSONSerialization.data(withJSONObject: recs).write(to: lib.appendingPathComponent("catalog.json"))
    if !excluded.isEmpty {
        let ex: [String: Any] = ["videos": Dictionary(uniqueKeysWithValues: excluded.map { ($0, "test") })]
        try JSONSerialization.data(withJSONObject: ex).write(to: lib.appendingPathComponent("video-exclusions.json"))
    }
    return root
}

let small = try library("Small", videos: ["v1", "v2"])
let medium = try library("Medium", videos: ["v2", "v3", "v4"], excluded: ["v4"])
let history = ["v1", "v2", "v3", "v4", "gone"]   // newest first, from every library this iPad has opened

Library.shared.useForTesting(small)
check("Small library: only its own started videos", VideoResume.held(history) == ["v1", "v2"], "\(VideoResume.held(history))")

Library.shared.useForTesting(medium)
check("after switching to Medium: Small's v1 leaves the list, Medium's v3 joins", VideoResume.held(history) == ["v2", "v3"],
      "\(VideoResume.held(history))")
check("a video the library excludes is not offered", !VideoResume.held(history).contains("v4"))

// The default catalog lookup reads the open library: a 10-minute video left at 9:15 with no saved length is not offered.
let timed = try library("Timed", videos: ["ten"], durations: ["ten": 600])
Library.shared.useForTesting(timed)
check("the open library's length is used when none was saved", !VideoResume.offers("ten", at: 555, saved: 0))
check("the open library's length is used when they differ", VideoResume.offers("ten", at: 300, saved: 320) )
check("a video the library doesn't list falls back to its saved length", !VideoResume.offers("gone", at: 555, saved: 600))

Library.shared.useForTesting(here.appendingPathComponent("Missing/LastbookData"))
check("no readable catalog: nothing is offered", VideoResume.held(history).isEmpty, "\(VideoResume.held(history))")

// ------------------------------------------------------------------ newest: the kept history ----
// Entries are their own update times (seconds since 2001), so `updated` is the identity.
let at = { (s: Double) in Date(timeIntervalSinceReferenceDate: s) }
func ids(_ d: [String: Date]) -> [String] { d.keys.sorted() }
func history(_ n: Int) -> [String: Date] { Dictionary(uniqueKeysWithValues: (0..<n).map { (String(format: "v%03d", $0), at(Double($0))) }) }

check("the limit is desktop's 60", VideoResume.historyLimit == 60)
check("60 videos: all kept", VideoResume.newest(history(60), updated: { $0 }).count == 60)
check("empty history stays empty", VideoResume.newest([String: Date](), updated: { $0 }).isEmpty)
let kept61 = VideoResume.newest(history(61), updated: { $0 })
check("61 videos: the oldest one goes", kept61.count == 60 && kept61["v000"] == nil && kept61["v060"] != nil, "\(ids(kept61).prefix(3))")
let kept200 = VideoResume.newest(history(200), updated: { $0 })
check("200 videos: the newest 60 stay", ids(kept200) == (140..<200).map { String(format: "v%03d", $0) }, "\(ids(kept200).prefix(3))")
check("a smaller limit", ids(VideoResume.newest(history(5), limit: 2, updated: { $0 })) == ["v003", "v004"])
check("a limit of 0 keeps nothing", VideoResume.newest(history(5), limit: 0, updated: { $0 }).isEmpty)
check("a negative limit keeps nothing", VideoResume.newest(history(5), limit: -1, updated: { $0 }).isEmpty)

// ------------------------------------------------------------------ saving ----
/// One save, as VideoProgress.save() makes it, at this clock time.
func save(_ id: String, _ t: Double, in d: [String: Date], limit: Int = VideoResume.historyLimit) -> [String: Date] {
    VideoResume.saving(id, at(t), in: d, limit: limit, updated: \.self)
}
func newestFirst(_ d: [String: Date]) -> [String] { d.sorted { $0.value > $1.value }.map(\.key) }

check("the first save", save("a", 5, in: [:]) == ["a": at(5)])
let normal = save("a", 1_000, in: history(60))
check("with the clock right, a save keeps its own time and the oldest goes",
      normal.count == 60 && normal["a"] == at(1_000) && normal["v000"] == nil && normal["v001"] != nil)
check("saving a kept video again drops nothing", ids(save("v000", 1_000, in: history(60))) == ids(history(60)))
check("a save at the same time as another comes after it", newestFirst(save("z", 5, in: ["a": at(5)])) == ["z", "a"])

// The clock goes back: 60 entries dated ahead of it. Videos watched since then stay, and the oldest of the 60 go.
let ahead = history(60).mapValues { $0.addingTimeInterval(1_000) }
let savedA = save("a", 0, in: ahead)
check("clock back, one save: it stays, at 60", savedA.count == 60 && savedA["a"] != nil && savedA["v000"] == nil)
let savedB = save("b", 4, in: savedA)
check("clock back, two saves: both stay, at 60",
      savedB.count == 60 && savedB["a"] != nil && savedB["b"] != nil && savedB["v000"] == nil && savedB["v001"] == nil
          && savedB["v002"] != nil, "\(newestFirst(savedB).prefix(3))")
check("clock back: the newest come first", Array(newestFirst(savedB).prefix(3)) == ["b", "a", "v059"], "\(newestFirst(savedB).prefix(3))")
let backToA = save("a", 8, in: savedB)
check("clock back: going back to the first video puts it first", Array(newestFirst(backToA).prefix(2)) == ["a", "b"] && backToA.count == 60)
var repeated = savedB
for t in 0..<100 { repeated = save("b", Double(4 + 4 * t), in: repeated) }
check("clock back: the saves while one video plays do not push its time on", repeated["b"] == savedB["b"])
let caughtUp = save("c", 5_000, in: backToA)
check("once the clock catches up, a save keeps its own time", caughtUp["c"] == at(5_000) && caughtUp.count == 60)
var sixty = ahead
for n in 0..<60 { sixty = save(String(format: "w%02d", n), Double(n), in: sixty) }
check("clock back, 60 saves: exactly those 60 stay", ids(sixty) == (0..<60).map { String(format: "w%02d", $0) })
check("a limit of 1 holds only the video just saved", ids(save("a", 0, in: ahead, limit: 1)) == ["a"])

// Equal times: broken by id, so the same history always keeps the same videos.
// 50 tied keys, rebuilt 20 times: without the tie-break, hash order would almost surely pick other keys at least once.
let tiedKeys = (0..<50).map { String(format: "t%02d", $0) }
let tiedRuns = (0..<20).map { _ in
    ids(VideoResume.newest(Dictionary(uniqueKeysWithValues: tiedKeys.shuffled().map { ($0, at(5)) }), limit: 3, updated: { $0 }))
}
check("equal times keep the lowest ids, every time", tiedRuns.allSatisfy { $0 == ["t00", "t01", "t02"] }, "\(Set(tiedRuns.map { "\($0)" }))")

// ------------------------------------------------------------------ the fixture folder ----
// A run inside a folder that already holds a file: cleaning up removes only the run's own folder.
let nestParent = here.appendingPathComponent("Parent")
try fm.createDirectory(at: nestParent, withIntermediateDirectories: true)
let keep = nestParent.appendingPathComponent("keep.txt")
try Data("keep".utf8).write(to: keep)
let nested = try FixtureRun(in: nestParent)
try Data("x".utf8).write(to: nested.dir.appendingPathComponent("fixture.json"))
check("each run gets its own new folder", nested.dir.deletingLastPathComponent().path == nestParent.path && nested.dir.lastPathComponent.hasPrefix("run-"))
check("two runs never share a folder", try FixtureRun(in: nestParent).dir != nested.dir)
nested.cleanUp()
check("cleaning up removes the run's folder", !fm.fileExists(atPath: nested.dir.path))
check("a file already in the given folder survives", (try? String(contentsOf: keep, encoding: .utf8)) == "keep")

run.cleanUp()
let parentAfter = Set((try? fm.contentsOfDirectory(atPath: parent.path)) ?? [])
check("after the run: its folder is gone", !fm.fileExists(atPath: here.path))
check("after the run: everything that was in the given folder is still there", parentBefore.isSubset(of: parentAfter),
      "\(parentBefore.subtracting(parentAfter).sorted())")

print("\npassed \(passed)  failed \(failed.count)")
exit(failed.isEmpty ? 0 : 1)
