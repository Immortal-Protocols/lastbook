import Foundation

/// When a started video is offered again: "Resume" on the watch page and "Continue watching" on the Videos home.
/// Port of web/app.js canResume() and resumable(). Watch progress is kept per iPad, across every library opened on it,
/// so the list shows only the videos the open library holds, as desktop does.
enum VideoResume {
    /// Far enough in (more than 15 s), and not at the end (more than 20 s left). A duration that is 0 or less, or not a
    /// finite number, is unknown, so only the first rule applies (desktop's `!dur`). A time that is not finite never resumes.
    static func canResume(at t: Double, duration d: Double) -> Bool {
        guard t.isFinite, t > 15 else { return false }
        guard d.isFinite, d > 0 else { return true }
        return t < d - 20
    }

    /// The ids, in the order given, that the open library holds: those /api/doc/<id> would answer (desktop's held()).
    /// `holds` is the library check; tests pass their own.
    static func held(_ ids: [String], holds: (String) -> Bool = { Catalog.shared.get($0) != nil }) -> [String] {
        ids.filter(holds)
    }
}
