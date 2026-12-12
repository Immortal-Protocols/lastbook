import Foundation

/// When a started video is offered again: "Resume" on the watch page and "Continue watching" on the Videos home.
/// Port of web/app.js canResume(), isWatched() and resumable(). Watch progress is kept per iPad, across every library
/// opened on it, so the list shows only the videos the open library holds, as desktop does.
enum VideoResume {
    /// Far enough in (more than 15 s), and not at the end (more than 20 s left). A duration that is 0 or less, or not a
    /// finite number, is unknown, so only the first rule applies (desktop's `!dur`). A time that is not finite never resumes.
    static func canResume(at t: Double, duration d: Double) -> Bool {
        guard t.isFinite, t > 15 else { return false }
        guard d.isFinite, d > 0 else { return true }
        return t < d - 20
    }

    /// Left at 90% of the video or later: it counts as watched. With an unknown duration it never does. Desktop can also
    /// mark a video watched by hand; the iPad has no such mark.
    static func isWatched(at t: Double, duration d: Double) -> Bool {
        guard t.isFinite, d.isFinite, d > 0 else { return false }
        return t >= d * 0.9
    }

    /// Worth offering again: there is a place to resume, and the video is not already watched.
    static func offers(at t: Double, duration d: Double) -> Bool { canResume(at: t, duration: d) && !isWatched(at: t, duration: d) }

    /// The ids, in the order given, that the open library holds: those /api/doc/<id> would answer (desktop's held()).
    /// `holds` is the library check; tests pass their own.
    static func held(_ ids: [String], holds: (String) -> Bool = { Catalog.shared.get($0) != nil }) -> [String] {
        ids.filter(holds)
    }
}
