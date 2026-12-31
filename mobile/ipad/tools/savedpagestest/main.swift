import Foundation

// Mac test tool: the Transcript box of a saved web page (Engine/SavedPages.swift) reads caption escapes as the
// characters they stand for, as desktop's engine/saved_pages.py does. No files, pack, simulator or device.
//
//   tools/build_savedpagestest.sh && build/savedpagestest
//
// Each check prints PASS or FAIL. Exit 0 when every check passes, 1 otherwise.

var passed = 0, failed = 0
func check(_ name: String, _ got: String, _ want: String) {
    if got == want { passed += 1; print("PASS  \(name)") } else { failed += 1; print("FAIL  \(name)  — got \(got.debugDescription), want \(want.debugDescription)") }
}

/// The transcript of a captions file holding these lines in one cue.
func transcript(_ lines: String) -> String {
    SavedPages.transcriptText(Array("WEBVTT\n\n00:01.000 --> 00:05.000\n\(lines)\n".utf8))
}

// (caption line, transcript, what)
let rules: [(String, String, String)] = [
    ("&gt;&gt; PROFESSOR: Salt &amp; water, 1 &lt; 2.", ">> PROFESSOR: Salt & water, 1 < 2.", "the named escapes captions use"),
    ("It&#39;s &#x41;&#66;", "It's AB", "numbered escapes"),
    ("Left&lrm; right&rlm; end", "Left\u{200E} right\u{200F} end", "WebVTT's direction marks"),
    ("<v Ann>Type &lt;b&gt; here</v>", "Type <b> here", "an escaped tag is text, not a tag to take out"),
    ("&amp;lt;", "&lt;", "decoded once, not twice"),
    ("Fish & chips; R&D", "Fish & chips; R&D", "a bare & is left as it is"),
    ("&nbsp;Boil it.&nbsp;", "Boil it.", "a hard space at either end is trimmed"),
    ("First\n&nbsp;\nSecond", "First Second", "a line that is only a hard space adds nothing"),
    ("Salt &amp; water\nSalt & water", "Salt & water", "lines that read the same are not repeated"),
]
for (line, want, what) in rules { check(what, transcript(line), want) }

// The whole page: escaped once, so the web view shows >> and &.
let page = Array("<html><head></head><body><video><track src=\"a.vtt\"></video></body></html>".utf8)
let vtt = Array("WEBVTT\n\n00:01.000 --> 00:05.000\n&gt;&gt; Salt &amp; water\n".utf8)
let out = String(decoding: SavedPages.rewrite(page) { _ in vtt }, as: UTF8.self)
let box = out.range(of: #"(?<=<summary>Transcript</summary><p>).*?(?=</p>)"#, options: .regularExpression).map { String(out[$0]) } ?? "(no transcript box)"
check("the saved page escapes the transcript once", box, "&gt;&gt; Salt &amp; water")

print("\(passed) pass, \(failed) fail")
exit(failed == 0 ? 0 : 1)
