import Foundation

// Mac test tool: when a started video is offered again (Engine/VideoResume.swift), and that "Continue watching" keeps
// only the videos the open library holds, as desktop's web/app.js canResume(), isWatched() and resumable() do. Tiny fixture
// libraries made under build/video-resume/test/; no real pack, simulator or device.
//
//   tools/build_videoresumetest.sh && build/videoresumetest
//
// Each check prints PASS or FAIL. Exit 0 when every check passes, 1 otherwise.

let here = URL(fileURLWithPath: CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "build/video-resume/test")
let fm = FileManager.default
try? fm.removeItem(at: here)
try fm.createDirectory(at: here, withIntermediateDirectories: true)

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

// ------------------------------------------------------------------ held, with a given check ----
let some: Set<String> = ["b", "d"]
check("held keeps order and drops what the check refuses", VideoResume.held(["d", "a", "b", "c"], holds: some.contains) == ["d", "b"])
check("held of nothing is nothing", VideoResume.held([], holds: { _ in true }).isEmpty)
check("held with no video held is empty", VideoResume.held(["a", "b"], holds: { _ in false }).isEmpty)
check("held keeps repeated ids as given", VideoResume.held(["b", "b"], holds: some.contains) == ["b", "b"])

// ------------------------------------------------------------------ held, against the open library's catalog ----
/// A LastbookData folder whose catalog lists these video ids, and optional video-exclusions.json.
func library(_ name: String, videos: [String], excluded: [String] = []) throws -> URL {
    let root = here.appendingPathComponent(name).appendingPathComponent("LastbookData")
    let lib = root.appendingPathComponent("library-data")
    try fm.createDirectory(at: lib, withIntermediateDirectories: true)
    let recs: [[String: Any]] = videos.map { ["id": $0, "kind": "video", "path": "videos/\($0).mp4", "title": "Video \($0)"] }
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

Library.shared.useForTesting(here.appendingPathComponent("Missing/LastbookData"))
check("no readable catalog: nothing is offered", VideoResume.held(history).isEmpty, "\(VideoResume.held(history))")

print("\npassed \(passed)  failed \(failed.count)")
exit(failed.isEmpty ? 0 : 1)
