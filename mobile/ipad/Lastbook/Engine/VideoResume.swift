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

    /// The length a saved place is judged by: the open library's catalog length when it is known (more than 0 and finite),
    /// otherwise the length saved with the place. As desktop's watch page does (`d.duration || p.d`).
    static func duration(catalog c: Double?, saved s: Double) -> Double {
        if let c, c.isFinite, c > 0 { return c }
        return s
    }

    /// The length to save with a place: the catalog's, else the player's, else the one saved before. The player is gone
    /// once a video has failed, and that must not erase a length already known. 0 when there is none.
    static func lengthToSave(catalog c: Double?, player p: Double?, previous: Double?) -> Double {
        duration(catalog: c, saved: duration(catalog: p, saved: duration(catalog: previous, saved: 0)))
    }

    /// Whether to offer this video's saved place again. Continue watching and the watch page's Resume offer both ask this,
    /// so they always agree. `catalog` gives a video's catalog length (nil when the open library doesn't list it); tests
    /// pass their own.
    static func offers(_ id: String, at t: Double, saved s: Double,
                       catalog: (String) -> Double? = { Catalog.shared.get($0)?.d("duration") }) -> Bool {
        offers(at: t, duration: duration(catalog: catalog(id), saved: s))
    }

    /// The ids, in the order given, that the open library holds: those /api/doc/<id> would answer (desktop's held()).
    /// `holds` is the library check; tests pass their own.
    static func held(_ ids: [String], holds: (String) -> Bool = { Catalog.shared.get($0) != nil }) -> [String] {
        ids.filter(holds)
    }

    /// How many videos' progress this iPad keeps, as desktop's setVprog() does.
    static let historyLimit = 60

    /// `all` with `entry` saved as the most recent video, cut to the newest `limit`. If the clock went back and others
    /// look newer, the entry's time moves just past theirs. So videos keep the order they were watched in, and the ones
    /// saved after the clock change are not dropped before older ones.
    static func saving<E>(_ id: String, _ entry: E, in all: [String: E], limit: Int = historyLimit,
                          updated: WritableKeyPath<E, Date>) -> [String: E] {
        var next = all, e = entry
        next[id] = nil
        if let newest = next.values.map({ $0[keyPath: updated] }).max(), newest >= e[keyPath: updated] {
            e[keyPath: updated] = newest.addingTimeInterval(0.001)
        }
        next[id] = e
        return Self.newest(next, limit: limit, updated: { $0[keyPath: updated] })
    }

    /// The `limit` most recently updated entries of `all`. Equal times are broken by id, so the result never depends on
    /// dictionary order.
    static func newest<E>(_ all: [String: E], limit: Int = historyLimit, updated: (E) -> Date) -> [String: E] {
        guard limit > 0 else { return [:] }
        if all.count <= limit { return all }
        let sorted = all.sorted {
            let a = updated($0.value), b = updated($1.value)
            return a != b ? a > b : $0.key < $1.key
        }
        return Dictionary(uniqueKeysWithValues: sorted.prefix(limit).map { ($0.key, $0.value) })
    }
}
