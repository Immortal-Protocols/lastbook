import Foundation
import CryptoKit

/// Installing a library pack from its zip (desktop engine/setup/install.py unpack/switch/apply_pending, api.py _do_pack):
///
///   <parent>/LastbookData.setup/unpack/LastbookData    the new library, built here from the zip (stage)
///   <parent>/LastbookData                              the library (on iPad: Documents/LastbookData)
///   <parent>/LastbookData.old-<date>                   the library it replaced, kept until the person deletes it
///
/// The zip must hold everything under a LastbookData/ top folder. Switching is two renames on one disk; if the new
/// library does not open (no catalog) the old one is put back. What belongs to the person, not the pack, moves to the
/// new library: models, address indexes, the AI's on/off state.
enum PackInstall {
    struct Staged {
        let target: URL         // the library's place (Documents/LastbookData)
        let work: URL
        let newLib: URL         // LastbookData.setup/unpack/LastbookData
        let pack: String        // pack.json name
        let bytes: Int64
        let skippedVideoCopies: Bool
    }

    static let videoCopiesPrefix = "derived/video-compat/"
    static let indexHalves = [".json", ".sqlite"]   // receipt first, index last (both forward and on rollback)
    static let carryRecord = ".carry"               // beside the receipt while moving: which two files belong together
    static func pendingFile(_ settings: URL) -> URL { settings.appendingPathComponent("pack-pending.json") }

    struct CarryFileStat: Equatable {
        let size: Int64
        let mtimeNs: Int64
        let ctimeNs: Int64
        let ino: UInt64
    }

    struct SimulatedCrash: Error {}                                 // Mac test tool only: stop mid-carry without undo
    nonisolated(unsafe) static var testFailMoveAside = false        // Mac test tool only: fail moving the old library aside
    nonisolated(unsafe) static var testFailAfterMoveAside = false   // Mac test tool only: fail between the two renames
    nonisolated(unsafe) static var testCarryMove: ((URL, URL) throws -> Void)? = nil
    nonisolated(unsafe) static var testStat: ((URL) -> CarryFileStat?)? = nil
    nonisolated(unsafe) static var testCarryRecordWrite: ((URL, [String: Any]) throws -> Void)? = nil

    private enum PendingState {
        case none
        case otherTarget
        case completedSwitch([String: Any])
        case pendingRecovery([String: Any])
        case corruptRecord
    }

    private static func directoryHasFiles(_ dir: URL) -> Bool {
        let fm = FileManager.default
        var isDir: ObjCBool = false
        guard fm.fileExists(atPath: dir.path, isDirectory: &isDir) else { return false }
        if !isDir.boolValue { return true }
        guard let en = fm.enumerator(at: dir, includingPropertiesForKeys: [.isDirectoryKey]) else { return true }
        for case let u as URL in en {
            let isSubDir = (try? u.resourceValues(forKeys: [.isDirectoryKey]))?.isDirectory ?? false
            if !isSubDir { return true }
        }
        return false
    }

    private static func dependentRecoveryItems(for target: URL) -> [String] {
        let fm = FileManager.default
        var items: [String] = []
        let work = ZipInstall.workFolder(target)
        let unpackDir = work.appendingPathComponent("unpack")
        if directoryHasFiles(unpackDir) { items.append("\(work.lastPathComponent)/unpack") }
        let failedDir = target.deletingLastPathComponent().appendingPathComponent(target.lastPathComponent + ".failed")
        if fm.fileExists(atPath: failedDir.path) { items.append(failedDir.lastPathComponent) }
        if !MapInstall.isLibrary(target) {
            let olds = oldLibraries(target)
                .map(\.url.lastPathComponent)
                .filter { $0.hasPrefix(target.lastPathComponent + ".old-") }
            items.append(contentsOf: olds)
        }
        return items
    }

    private static func hasDependentRecoveryData(for target: URL) -> Bool {
        !dependentRecoveryItems(for: target).isEmpty
    }

    private static func corruptPendingGuidance(target: URL) -> String {
        let items = dependentRecoveryItems(for: target)
        if items.isEmpty {
            return "Lastbook found an unreadable library switch record. Open Install Lastbook and tap Finish recovery to move it aside and unblock installs."
        }
        return "Lastbook found an unreadable library switch record while recovery files still exist in On My iPad › Lastbook (\(items.joined(separator: ", "))). Open Install Lastbook and tap Finish recovery to preserve those files and unblock installs."
    }

    static func corruptPendingNotice(for target: URL, settings: URL = MapInstall.defaultSettings) -> String? {
        guard case .corruptRecord = pendingState(for: target, settings: settings) else { return nil }
        return corruptPendingGuidance(target: target)
    }

    private static func recoveredStagingName(_ target: URL) -> URL {
        let fm = FileManager.default
        let f = DateFormatter(); f.dateFormat = "yyyyMMdd-HHmmss"; f.locale = Locale(identifier: "en_US_POSIX")
        let parent = target.deletingLastPathComponent()
        let stem = "\(target.lastPathComponent).old-recovered-\(f.string(from: Date()))"
        var dest = parent.appendingPathComponent(stem)
        var i = 2
        while fm.fileExists(atPath: dest.path) {
            dest = parent.appendingPathComponent("\(stem)-\(i)")
            i += 1
        }
        return dest
    }

    /// In-app recovery for an unreadable pack-pending.json (never bypasses valid pending recovery and never deletes
    /// library or staging files): moves any non-empty work/unpack aside as LastbookData.old-recovered-<timestamp> in
    /// On My iPad › Lastbook, then quarantines pack-pending.json to unblock installs.
    @discardableResult
    static func resolveCorruptPending(target: URL, settings: URL = MapInstall.defaultSettings) throws -> String {
        switch pendingState(for: target, settings: settings) {
        case .pendingRecovery:
            throw InstallError.refused("A library switch is still waiting to recover normally. Restart Lastbook first.")
        case .none, .otherTarget, .completedSwitch:
            return "No unreadable library switch record was found."
        case .corruptRecord:
            let work = ZipInstall.workFolder(target)
            let unpackDir = work.appendingPathComponent("unpack")
            var recoveredURL: URL? = nil
            if directoryHasFiles(unpackDir) {
                let dest = recoveredStagingName(target)
                do {
                    try carryMove(unpackDir, dest)
                } catch {
                    throw InstallError.activate("Lastbook could not move the unfinished staging files aside, so the unreadable switch record was kept.")
                }
                recoveredURL = dest
            }
            let q: URL
            do {
                q = try quarantinePending(pendingFile(settings))
            } catch {
                if let recoveredURL {
                    throw InstallError.activate("Moved unfinished staging files to \(recoveredURL.lastPathComponent) in On My iPad › Lastbook, but Lastbook could not move the unreadable switch record aside.")
                }
                throw InstallError.activate("Lastbook could not move the unreadable switch record aside.")
            }
            changed()
            if let recoveredURL {
                return "Moved unfinished staging files to \(recoveredURL.lastPathComponent) in On My iPad › Lastbook and moved the unreadable switch record aside as \(q.lastPathComponent). Open Files › On My iPad › Lastbook to copy recovered files, or tap Use a LastbookData folder to reopen an earlier library. You can install again now."
            }
            return "Moved the unreadable switch record aside as \(q.lastPathComponent). Any earlier or failed folders in On My iPad › Lastbook were kept — tap Use a LastbookData folder to reopen an earlier library, or open Files › On My iPad › Lastbook to inspect recovered files. You can install again now."
        }
    }

    private static func quarantinePending(_ pending: URL) throws -> URL {
        let fm = FileManager.default
        let f = DateFormatter(); f.dateFormat = "yyyyMMdd-HHmmss"; f.locale = Locale(identifier: "en_US_POSIX")
        let dir = pending.deletingLastPathComponent()
        let stem = "pack-pending.corrupt-\(f.string(from: Date()))"
        var dest = dir.appendingPathComponent("\(stem).json")
        var i = 2
        while fm.fileExists(atPath: dest.path) {
            dest = dir.appendingPathComponent("\(stem)-\(i).json")
            i += 1
        }
        try ZipInstall.move(pending, dest)
        return dest
    }

    private static func pendingState(for target: URL, settings: URL) -> PendingState {
        let pending = pendingFile(settings)
        guard FileManager.default.fileExists(atPath: pending.path) else { return .none }
        guard let d = ZipInstall.readJSON(pending) else { return .corruptRecord }
        guard d["kind"] as? String == "pack", let t = d["target"] as? String else { return .corruptRecord }
        guard ZipInstall.realPath(t) == ZipInstall.realPath(target.path) else { return .otherTarget }
        let work = ZipInstall.workFolder(target)
        let unpackNew = ZipInstall.realPath(work.appendingPathComponent("unpack/\(ZipInstall.dataName)").path)
        let failedNew = ZipInstall.realPath(target.deletingLastPathComponent().appendingPathComponent(target.lastPathComponent + ".failed").path)
        guard let n = d["new"] as? String,
              ZipInstall.realPath(n) == unpackNew || ZipInstall.realPath(n) == failedNew,
              let swNum = d["switched"] as? NSNumber, CFGetTypeID(swNum) == CFBooleanGetTypeID() else {
            return .corruptRecord
        }
        if let rawOld = d["old"] {
            guard let oldStr = rawOld as? String else { return .corruptRecord }
            let oldURL = URL(fileURLWithPath: oldStr)
            guard ZipInstall.realPath(oldURL.deletingLastPathComponent().path) == ZipInstall.realPath(target.deletingLastPathComponent().path),
                  oldURL.lastPathComponent.hasPrefix(target.lastPathComponent + ".old-") else {
                return .corruptRecord
            }
        }
        if swNum.boolValue && MapInstall.isLibrary(target) {
            return .completedSwitch(d)
        }
        return .pendingRecovery(d)
    }

    // ------------------------------------------------------------------ stage ----
    /// Checks every member, then unpacks. `includeVideoCopies`: the H.264 copies under derived/video-compat/ are written only
    /// when this iPad needs them (VideoCompat.needsH264). `entry` (from the download list) gives the size limit and revision.
    static func stage(zip: URL, target: URL, entry: CatalogEntry?, includeVideoCopies: Bool,
                      settings: URL = MapInstall.defaultSettings,
                      progress: (Int64, Int64) -> Void = { _, _ in }, isCancelled: () -> Bool = { false }) throws -> Staged {
        switch pendingState(for: target, settings: settings) {
        case .pendingRecovery:
            throw InstallError.activate("A previous library switch has not finished recovering yet. Restart Lastbook before installing another library.")
        case .corruptRecord:
            throw InstallError.activate(corruptPendingGuidance(target: target))
        case .none, .otherTarget, .completedSwitch:
            break
        }
        let z = try ZipInstall.open(zip, what: "pack")
        let (members, total) = try ZipInstall.checkZip(z, installedBytes: entry?.installedBytes)
        guard let pj = members.first(where: { $0.parts == [ZipInstall.dataName, "pack.json"] })?.entry,
              let pack = try? JSONSerialization.jsonObject(with: ZipInstall.readSmall(z, pj)) as? [String: Any] else {
            throw InstallError.refused("This zip is not a Lastbook pack (it has no LastbookData/pack.json).")
        }
        if let rev = entry?.revision, (pack["content_revision"] as? String) != rev {
            throw InstallError.refused("The library content version does not match this download.")
        }
        guard members.contains(where: { $0.parts == [ZipInstall.dataName, "library-data", "catalog.json"] }) else {
            throw InstallError.refused("The unpacked pack has no library catalog in it.")
        }
        try FileManager.default.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
        let work = try ZipInstall.ensureWorkFolder(target)
        let skip: (String) -> Bool = { !includeVideoCopies && ($0 + "/").hasPrefix(videoCopiesPrefix) }
        let lib = try ZipInstall.unpack(z, members, total: total, into: work.appendingPathComponent("unpack"), margin: 512 << 20, what: "pack",
                                        skip: skip, progress: progress, isCancelled: isCancelled)
        guard MapInstall.isLibrary(lib) else { throw InstallError.refused("The unpacked pack has no library catalog in it.") }
        let name = (pack["name"] as? String) ?? entry?.id ?? "custom"
        // Refreshing the same pack keeps an installed state map (install.copy_map; clones on APFS, so no extra room).
        if let cur = ZipInstall.readJSON(target.appendingPathComponent("pack.json")), cur["name"] as? String == name,
           MapInstall.mapName(target) != "base" {
            try copyMap(from: target, to: lib)
        }
        try? ZipInstall.writeJSON(lib.appendingPathComponent("setup-pack.json"),
                                  ["pack": name, "installed": ISO8601DateFormatter().string(from: Date()), "files": [zip.lastPathComponent]])
        return Staged(target: target, work: work, newLib: lib, pack: name, bytes: total, skippedVideoCopies: !includeVideoCopies)
    }

    static func copyMap(from old: URL, to new: URL) throws {
        let fm = FileManager.default
        for rel in MapInstall.mapFiles(new) { try? fm.removeItem(at: new.appendingPathComponent(rel)) }
        for rel in MapInstall.mapFiles(old) {
            let d = new.appendingPathComponent(rel)
            try fm.createDirectory(at: d.deletingLastPathComponent(), withIntermediateDirectories: true)
            try fm.copyItem(at: old.appendingPathComponent(rel), to: d)
        }
    }

    /// A pack installed together with a state map: the map's files replace the pack's own map set inside the staged library.
    static func replaceMap(in s: Staged, with map: MapInstall.Staged) throws {
        try MapInstall.checkMap(map.newLib)
        for rel in MapInstall.mapFiles(s.newLib) { try? FileManager.default.removeItem(at: s.newLib.appendingPathComponent(rel)) }
        for rel in MapInstall.mapFiles(map.newLib) { try ZipInstall.move(map.newLib.appendingPathComponent(rel), s.newLib.appendingPathComponent(rel)) }
    }

    // ------------------------------------------------------------------ switching ----
    static func oldName(_ target: URL) -> URL {
        let f = DateFormatter(); f.dateFormat = "yyyyMMdd"; f.locale = Locale(identifier: "en_US_POSIX")
        let base = target.deletingLastPathComponent().appendingPathComponent("\(target.lastPathComponent).old-\(f.string(from: Date()))")
        var p = base, i = 2
        while FileManager.default.fileExists(atPath: p.path) { p = base.deletingLastPathComponent().appendingPathComponent("\(base.lastPathComponent)-\(i)"); i += 1 }
        return p
    }

    /// POSIX stat for carry-over identity without reading the index (size, mtime, ctime, inode).
    static func realFileStat(_ url: URL) -> CarryFileStat? {
        var st = stat()
        guard stat(url.path, &st) == 0, (st.st_mode & S_IFMT) == S_IFREG else { return nil }
        let (mSec, mOvf1) = Int64(st.st_mtimespec.tv_sec).multipliedReportingOverflow(by: 1_000_000_000)
        let (mtimeNs, mOvf2) = mSec.addingReportingOverflow(Int64(st.st_mtimespec.tv_nsec))
        let (cSec, cOvf1) = Int64(st.st_ctimespec.tv_sec).multipliedReportingOverflow(by: 1_000_000_000)
        let (ctimeNs, cOvf2) = cSec.addingReportingOverflow(Int64(st.st_ctimespec.tv_nsec))
        guard !mOvf1, !mOvf2, !cOvf1, !cOvf2 else { return nil }
        return CarryFileStat(size: Int64(st.st_size), mtimeNs: mtimeNs, ctimeNs: ctimeNs, ino: UInt64(st.st_ino))
    }

    private static func fileStat(_ url: URL) throws -> CarryFileStat {
        let got = testStat != nil ? testStat!(url) : realFileStat(url)
        guard let st = got else { throw CocoaError(.fileReadNoSuchFile, userInfo: [NSFilePathErrorKey: url.path]) }
        return st
    }

    private static func carryMove(_ from: URL, _ to: URL) throws {
        if let hook = testCarryMove {
            try hook(from, to)
        } else {
            try ZipInstall.move(from, to)
        }
    }

    /// Identity of a receipt/index pair without reading the index; nil when the disk has no distinct change time
    /// (FAT/exFAT report mtime as ctime), in which case no .carry record is written and stopped carries fail closed.
    private static func carryStamp(receipt: URL, index: URL) throws -> (receipt: String, index: [String])? {
        let st = try fileStat(index)
        if st.ctimeNs == st.mtimeNs { return nil }
        let data = try Data(contentsOf: receipt)
        let digest = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
        return (digest, [String(st.size), String(st.mtimeNs), String(st.ctimeNs), String(st.ino)])
    }

    private static func recordCarry(src: URL, dest: URL, id: String) throws {
        guard let stamp = try carryStamp(receipt: src.appendingPathComponent("\(id).json"),
                                         index: src.appendingPathComponent("\(id).sqlite")) else { return }
        let recURL = dest.appendingPathComponent("\(id)\(carryRecord)")
        let dict: [String: Any] = ["receipt": stamp.receipt, "index": stamp.index]
        if let hook = testCarryRecordWrite {
            try hook(recURL, dict)
        } else {
            try ZipInstall.writeJSON(recURL, dict)
        }
    }

    private static func carryRecorded(src: URL, dest: URL, id: String, hereHalf: String) -> Bool {
        let receipt = (hereHalf == ".json" ? src : dest).appendingPathComponent("\(id).json")
        let index = (hereHalf == ".sqlite" ? src : dest).appendingPathComponent("\(id).sqlite")
        let recURL = receipt.deletingPathExtension().appendingPathExtension("carry")
        guard let stamp = try? carryStamp(receipt: receipt, index: index),
              let saved = ZipInstall.readJSON(recURL),
              saved.count == 2,
              let savedReceipt = saved["receipt"] as? String,
              let savedIndex = saved["index"] as? [String] else { return false }
        return savedReceipt == stamp.receipt && savedIndex == stamp.index
    }

    private static func dropCarryRecord(src: URL, dest: URL, id: String) {
        let fm = FileManager.default
        for folder in [src, dest] {
            try? fm.removeItem(at: folder.appendingPathComponent("\(id)\(carryRecord)"))
        }
    }

    /// Move an address index and its receipt together or not at all (desktop install._carry_index).
    private static func carryIndex(src: URL, dest: URL, id: String, moved: inout [String]) throws {
        let fm = FileManager.default
        let here = indexHalves.filter { ZipInstall.isFile(src.appendingPathComponent(id + $0)) }
        let there = indexHalves.filter { fm.fileExists(atPath: dest.appendingPathComponent(id + $0).path) }
        var toMove = here
        var strayReceiptData: Data? = nil

        if here.count == 2 && !there.contains(".sqlite") {
            let destReceipt = dest.appendingPathComponent("\(id).json")
            if ZipInstall.isFile(destReceipt) {
                strayReceiptData = try? Data(contentsOf: destReceipt)
            }
            try recordCarry(src: src, dest: dest, id: id)
        } else if here.count == 1 && there.count == 1 && here != there
            && carryRecorded(src: src, dest: dest, id: id, hereHalf: here[0]) {
            moved.append("derived/geo/addresses/\(id)\(there[0])")
        } else if here.count != 1 || !there.isEmpty {
            toMove = []
        }

        if toMove.count == 2 {
            let srcReceipt = src.appendingPathComponent("\(id).json")
            let destReceipt = dest.appendingPathComponent("\(id).json")
            let srcIndex = src.appendingPathComponent("\(id).sqlite")
            let destIndex = dest.appendingPathComponent("\(id).sqlite")

            do {
                try carryMove(srcReceipt, destReceipt)
            } catch is SimulatedCrash {
                throw SimulatedCrash()
            } catch {
                dropCarryRecord(src: src, dest: dest, id: id)
                throw error
            }
            moved.append("derived/geo/addresses/\(id).json")

            do {
                try carryMove(srcIndex, destIndex)
            } catch is SimulatedCrash {
                throw SimulatedCrash()
            } catch {
                do {
                    try carryMove(destReceipt, srcReceipt)
                    if let i = moved.lastIndex(of: "derived/geo/addresses/\(id).json") { moved.remove(at: i) }
                    if let strayReceiptData {
                        try? strayReceiptData.write(to: destReceipt, options: .atomic)
                    }
                    dropCarryRecord(src: src, dest: dest, id: id)
                } catch {
                    // Undo of receipt failed: keep .carry beside destReceipt so recovery knows the two belong together.
                }
                throw error
            }
            moved.append("derived/geo/addresses/\(id).sqlite")
        } else {
            for h in toMove {
                try carryMove(src.appendingPathComponent(id + h), dest.appendingPathComponent(id + h))
                moved.append("derived/geo/addresses/\(id)\(h)")
            }
        }
        dropCarryRecord(src: src, dest: dest, id: id)
    }

    /// install.carry_over: the model files, address indexes, the AI's setting and (iPad) the H.264 video copies go with the person.
    static func carryOver(_ old: URL, _ new: URL) {
        var moved: [String] = []
        try? carryOverChecked(old, new, moved: &moved)
    }

    /// Throwing/tracking carry-over used by activate so a partial failure rolls back cleanly and refuses the switch.
    static func carryOverChecked(_ old: URL, _ new: URL, moved: inout [String]) throws {
        let fm = FileManager.default
        let models = old.appendingPathComponent("models")
        var isDir: ObjCBool = false
        if fm.fileExists(atPath: models.path, isDirectory: &isDir), isDir.boolValue {
            for n in try fm.contentsOfDirectory(atPath: models.path).sorted() {
                let s = models.appendingPathComponent(n), d = new.appendingPathComponent("models/\(n)")
                if ZipInstall.isFile(s) && !fm.fileExists(atPath: d.path) {
                    try carryMove(s, d)
                    moved.append("models/\(n)")
                }
            }
        }
        let addr = old.appendingPathComponent("derived/geo/addresses")
        isDir = false
        if fm.fileExists(atPath: addr.path, isDirectory: &isDir), isDir.boolValue {
            let destDir = new.appendingPathComponent("derived/geo/addresses")
            try fm.createDirectory(at: destDir, withIntermediateDirectories: true)
            var ids = Set<String>()
            for folder in [addr, destDir] {
                for n in (try? fm.contentsOfDirectory(atPath: folder.path)) ?? [] {
                    let stem: String
                    if n.hasSuffix(".sqlite") { stem = String(n.dropLast(7)) }
                    else if n.hasSuffix(".json") { stem = String(n.dropLast(5)) }
                    else if n.hasSuffix(carryRecord) { stem = String(n.dropLast(carryRecord.count)) }
                    else { continue }
                    if InstallCatalog.isAddressIndexID(stem) { ids.insert(stem) }
                }
            }
            for id in ids.sorted() {
                try carryIndex(src: addr, dest: destDir, id: id, moved: &moved)
            }
        }
        // The H.264 video copies (iPad only): kept when the new library brings none of its own. Copies whose original is
        // not in the new library are never served (VideoCompat matches each copy to its original's path).
        let vc = old.appendingPathComponent(VideoCopiesInstall.folder), nvc = new.appendingPathComponent(VideoCopiesInstall.folder)
        if fm.fileExists(atPath: vc.appendingPathComponent("manifest.json").path) && !fm.fileExists(atPath: nvc.path) {
            try carryMove(vc, nvc)
            moved.append(VideoCopiesInstall.folder)
        }
        let st = old.appendingPathComponent("derived/llm/state.json"), nd = new.appendingPathComponent("derived/llm/state.json")
        if ZipInstall.isFile(st) && !fm.fileExists(atPath: nd.path) {
            try? fm.createDirectory(at: nd.deletingLastPathComponent(), withIntermediateDirectories: true)
            try? fm.copyItem(at: st, to: nd)
        }
    }

    /// Undo carryOverChecked after a failed step (desktop install._refuse_carried_back): receipts move back before indexes.
    private static func rollbackCarried(_ carried: [String], from newLib: URL, to target: URL) -> [String] {
        let fm = FileManager.default
        let addrPrefix = "derived/geo/addresses/"
        var stuck: [String] = []
        var stuckSet = Set<String>()
        var pairIDs = Set<String>()
        var touchedAddrIDs = Set<String>()
        let carriedSet = Set(carried)
        for rel in carried where rel.hasPrefix(addrPrefix) {
            let name = String(rel.dropFirst(addrPrefix.count))
            if name.hasSuffix(".sqlite") {
                let id = String(name.dropLast(7))
                touchedAddrIDs.insert(id)
                if carriedSet.contains("\(addrPrefix)\(id).json") { pairIDs.insert(id) }
            } else if name.hasSuffix(".json") {
                touchedAddrIDs.insert(String(name.dropLast(5)))
            }
        }
        let ordered = carried.sorted { a, b in
            let aSqlite = a.hasSuffix(".sqlite"), bSqlite = b.hasSuffix(".sqlite")
            if aSqlite != bSqlite { return !aSqlite }
            return a < b
        }
        for rel in ordered {
            let src = newLib.appendingPathComponent(rel)
            let back = target.appendingPathComponent(rel)
            var wroteCarryID: String? = nil
            do {
                if rel == VideoCopiesInstall.folder {
                    if fm.fileExists(atPath: src.path) && !fm.fileExists(atPath: back.path) {
                        try carryMove(src, back)
                    }
                    continue
                }
                if ZipInstall.isFile(src) && !fm.fileExists(atPath: back.path) {
                    if rel.hasPrefix(addrPrefix) {
                        let name = String(rel.dropFirst(addrPrefix.count))
                        if name.hasSuffix(".json") {
                            let id = String(name.dropLast(5))
                            if pairIDs.contains(id) && ZipInstall.isFile(src.deletingLastPathComponent().appendingPathComponent("\(id).sqlite")) {
                                try recordCarry(src: src.deletingLastPathComponent(), dest: back.deletingLastPathComponent(), id: id)
                                wroteCarryID = id
                            }
                        } else if name.hasSuffix(".sqlite") {
                            let id = String(name.dropLast(7))
                            if pairIDs.contains(id) && stuckSet.contains("\(addrPrefix)\(id).json") {
                                stuck.append(rel); stuckSet.insert(rel)
                                continue
                            }
                        }
                    }
                    try carryMove(src, back)
                }
            } catch {
                if let id = wroteCarryID {
                    try? fm.removeItem(at: back.deletingLastPathComponent().appendingPathComponent("\(id)\(carryRecord)"))
                }
                stuck.append(rel); stuckSet.insert(rel)
            }
        }
        let srcAddr = newLib.appendingPathComponent(addrPrefix)
        let backAddr = target.appendingPathComponent(addrPrefix)
        for id in touchedAddrIDs.sorted() {
            if indexHalves.allSatisfy({ ZipInstall.isFile(backAddr.appendingPathComponent(id + $0)) }) {
                dropCarryRecord(src: srcAddr, dest: backAddr, id: id)
            }
        }
        return stuck
    }

    enum Outcome: Equatable { case switched(old: URL?), restored(String) }

    private static func changed() {
        DBCache.shared.reset()
        Catalog.shared.reset()
        VideoCompat.shared.reset()
        NotificationCenter.default.post(name: MapInstall.didChange, object: nil)
    }

    /// Puts the staged library in place now (the iPad closes its databases instead of restarting). install.switch +
    /// apply_pending: if the new library then does not open, the old one is put back. Throws InstallError.activate when a
    /// rename fails (what was there is back).
    @discardableResult
    static func activate(_ s: Staged, settings: URL = MapInstall.defaultSettings) throws -> Outcome {
        let fm = FileManager.default
        guard MapInstall.isLibrary(s.newLib) else { throw InstallError.activate("The new library is not complete.") }
        let pending = pendingFile(settings)
        var rec: [String: Any] = ["kind": "pack", "new": s.newLib.path, "target": s.target.path, "switched": false, "written": Date().timeIntervalSince1970]
        DBCache.shared.reset()
        var old: URL? = nil
        var carried: [String] = []
        if fm.fileExists(atPath: s.target.path) {
            let o = oldName(s.target)
            old = o
            rec["old"] = o.path
            try? ZipInstall.writeJSON(pending, rec)
            if MapInstall.isLibrary(s.target) {
                do {
                    try carryOverChecked(s.target, s.newLib, moved: &carried)
                } catch {
                    let stuck = rollbackCarried(carried, from: s.newLib, to: s.target)
                    if stuck.isEmpty { try? fm.removeItem(at: pending) }
                    changed()
                    var msg = "Lastbook could not move your files into the new library. Close anything using them, then try again."
                    if !stuck.isEmpty { msg += " These files could not be moved back and are still here: \(stuck.joined(separator: ", "))" }
                    throw InstallError.activate(msg)
                }
            }
            do {
                if testFailMoveAside { throw CocoaError(.fileWriteUnknown) }
                try ZipInstall.move(s.target, o)
            } catch {
                let stuck = rollbackCarried(carried, from: s.newLib, to: s.target)
                if stuck.isEmpty { try? fm.removeItem(at: pending) }
                changed()
                var msg = "Lastbook could not move the old library aside. Close anything using it, then try again."
                if !stuck.isEmpty { msg += " These files could not be moved back and are still here: \(stuck.joined(separator: ", "))" }
                throw InstallError.activate(msg)
            }
        } else {
            try? ZipInstall.writeJSON(pending, rec)
        }
        do {
            if testFailAfterMoveAside { throw CocoaError(.fileWriteUnknown) }
            try ZipInstall.move(s.newLib, s.target)
        } catch {
            var stuck: [String] = []
            if let old {
                do {
                    try ZipInstall.move(old, s.target)
                    stuck = rollbackCarried(carried, from: s.newLib, to: s.target)
                } catch {
                    let still = carried.filter { fm.fileExists(atPath: s.newLib.appendingPathComponent($0).path) }
                    changed()
                    var msg = "Lastbook could not put the new library in place, nor the old one back. The old library is in \(old.path)."
                    if !still.isEmpty { msg += " These files of yours are still in the new library: \(still.joined(separator: ", "))" }
                    throw InstallError.activate(msg)
                }
            } else {
                stuck = rollbackCarried(carried, from: s.newLib, to: s.target)
            }
            if stuck.isEmpty { try? fm.removeItem(at: pending) }
            changed()
            var msg = "Lastbook could not put the new library in place."
            if !stuck.isEmpty { msg += " These files could not be moved back and are still here: \(stuck.joined(separator: ", "))" }
            throw InstallError.activate(msg)
        }
        rec["switched"] = true
        try? ZipInstall.writeJSON(pending, rec)
        let outcome = verifyOrRestore(target: s.target, old: old, pending: pending, record: rec)
        changed()
        return outcome
    }

    private static func verifyOrRestore(target: URL, old: URL?, pending: URL, record: [String: Any]) -> Outcome {
        let fm = FileManager.default
        if MapInstall.isLibrary(target) { return .switched(old: old) }
        guard let old, fm.fileExists(atPath: old.path) else { return .restored("The new library did not open.") }
        let broken = target.deletingLastPathComponent().appendingPathComponent(target.lastPathComponent + ".failed")
        try? fm.removeItem(at: broken)
        if fm.fileExists(atPath: target.path) {
            try? ZipInstall.move(target, broken)
        }
        if !fm.fileExists(atPath: target.path) {
            try? ZipInstall.move(old, target)
        }
        if !MapInstall.isLibrary(target) {
            var next = record
            next["switched"] = false
            if fm.fileExists(atPath: broken.path) { next["new"] = broken.path }
            try? ZipInstall.writeJSON(pending, next)
            return .restored("The new library did not open, and the previous library could not be put back yet.")
        }
        if fm.fileExists(atPath: broken.path) {
            var back: [String] = []
            do {
                try carryOverChecked(broken, target, moved: &back)
            } catch {
                var next = record
                next["switched"] = false
                next["new"] = broken.path
                try? ZipInstall.writeJSON(pending, next)
                return .restored("The new library did not open, and some files could not be moved back yet.")
            }
        }
        return .restored("The new library did not open, so Lastbook put the old one back.")
    }

    /// At launch, before the library opens: an interrupted switch is put right. Unreadable records with no dependent
    /// recovery files are quarantined aside without touching library data; those with dependent files fail closed with
    /// actionable guidance.
    @discardableResult
    static func recoverIfNeeded(target: URL, settings: URL = MapInstall.defaultSettings) -> Outcome? {
        let fm = FileManager.default
        let pending = pendingFile(settings)
        switch pendingState(for: target, settings: settings) {
        case .none, .otherTarget:
            return nil
        case .corruptRecord:
            if !hasDependentRecoveryData(for: target) {
                do {
                    let q = try quarantinePending(pending)
                    changed()
                    if MapInstall.isLibrary(target) {
                        return .restored("Lastbook found an unreadable library switch record with no unfinished files to recover, moved it aside as \(q.lastPathComponent), and kept your library.")
                    }
                    return .restored("Lastbook found an unreadable library switch record with no unfinished files to recover and moved it aside as \(q.lastPathComponent).")
                } catch {
                    changed()
                    return .restored(corruptPendingGuidance(target: target))
                }
            }
            changed()
            return .restored(corruptPendingGuidance(target: target))
        case .completedSwitch(let d):
            let old = (d["old"] as? String).map { URL(fileURLWithPath: $0) }
            let outcome = verifyOrRestore(target: target, old: old, pending: pending, record: d)
            changed()
            return outcome
        case .pendingRecovery(let d):
            let old = (d["old"] as? String).map { URL(fileURLWithPath: $0) }
            let outcome: Outcome
            if d["switched"] as? Bool == true {
                outcome = verifyOrRestore(target: target, old: old, pending: pending, record: d)
            } else {
                guard let n = d["new"] as? String else {
                    changed()
                    return .restored(corruptPendingGuidance(target: target))
                }
                let newURL = URL(fileURLWithPath: n)
                if !fm.fileExists(atPath: target.path) {
                    if let old {
                        if fm.fileExists(atPath: old.path) {
                            try? ZipInstall.move(old, target)
                        }
                        if !fm.fileExists(atPath: target.path) {
                            changed()
                            return .restored("The library switch was interrupted, and the previous library could not be put back yet.")
                        }
                    }
                }
                if fm.fileExists(atPath: target.path) && fm.fileExists(atPath: newURL.path) {
                    var back: [String] = []
                    do {
                        try carryOverChecked(newURL, target, moved: &back)
                    } catch {
                        changed()
                        return .restored("The library switch was interrupted, and some files could not be moved back yet.")
                    }
                }
                try? fm.removeItem(at: pending)
                outcome = .restored("The library switch was interrupted, so Lastbook kept the library you had.")
            }
            changed()
            return outcome
        }
    }

    /// The library opened: the pending file and the work folder go ONLY when pack-pending.json proves a completed switch
    /// for this target. Pending recovery (or a record for another target) is left untouched.
    static func cleanupAfterOpen(target: URL, settings: URL = MapInstall.defaultSettings) {
        guard case .completedSwitch = pendingState(for: target, settings: settings) else { return }
        let fm = FileManager.default
        try? fm.removeItem(at: pendingFile(settings))
        let work = ZipInstall.workFolder(target)
        for sub in ["downloads", "unpack"] { try? fm.removeItem(at: work.appendingPathComponent(sub)) }
        if let rest = try? fm.contentsOfDirectory(atPath: work.path), rest.isEmpty { try? fm.removeItem(at: work) }
    }

    /// Earlier libraries kept beside this one (LastbookData.old-<date>), with their size.
    static func oldLibraries(_ target: URL) -> [(url: URL, bytes: Int64)] {
        let parent = target.deletingLastPathComponent()
        return ((try? FileManager.default.contentsOfDirectory(atPath: parent.path)) ?? [])
            .filter { $0.hasPrefix(target.lastPathComponent + ".old-") || $0 == target.lastPathComponent + ".failed" }.sorted()
            .map { (parent.appendingPathComponent($0), ZipInstall.treeSize(parent.appendingPathComponent($0))) }
    }

    /// True for folders created during recovery or a failed switch (may hold the only copy of an index or model),
    /// false for ordinary earlier backups like LastbookData.old-20261230.
    static func isRecoveryFolder(_ u: URL, target: URL) -> Bool {
        let name = u.lastPathComponent
        return name == target.lastPathComponent + ".failed"
            || name.hasPrefix(target.lastPathComponent + ".old-recovered-")
    }

    /// True whenever deleting an earlier/recovery folder requires confirmation: either it is a recovery/failed folder,
    /// or there is no usable current library at `target` (so an ordinary `.old-*` backup may hold the user's only copy).
    static func needsDeleteConfirmation(_ u: URL, target: URL) -> Bool {
        isRecoveryFolder(u, target: target) || !MapInstall.isLibrary(target)
    }

    static func deleteOld(_ u: URL, target: URL, settings: URL = MapInstall.defaultSettings) throws {
        let uPath = ZipInstall.realPath(u.path)
        guard oldLibraries(target).contains(where: { ZipInstall.realPath($0.url.path) == uPath }) else {
            throw InstallError.refused("That is not an old library Lastbook kept.")
        }
        switch pendingState(for: target, settings: settings) {
        case .pendingRecovery(let d):
            let refs = [d["old"] as? String, d["new"] as? String].compactMap { $0 }.map(ZipInstall.realPath)
            if refs.contains(uPath) {
                throw InstallError.refused("That folder is still needed to finish recovering an interrupted library switch.")
            }
        case .corruptRecord:
            throw InstallError.refused("That folder is still needed to finish recovering an interrupted library switch.")
        case .none, .otherTarget, .completedSwitch:
            break
        }
        try FileManager.default.removeItem(at: u)
    }
}
