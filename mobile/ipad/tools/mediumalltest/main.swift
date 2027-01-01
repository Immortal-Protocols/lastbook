import Foundation

// Mac test tool: does the iPad installer (Engine/Install, read-only here) handle Medium and All the way desktop setup does
// (docs/SETUP-API.md "State maps": Medium has California built in and choosing another state replaces it; All has the
// whole US and needs no state map; addresses are per state for every pack)? Small fixtures only, made under
// build/medium-all/test/ (sparse files for the big sizes); no download, no real pack, no simulator or device.
//
//   tools/build_mediumalltest.sh && build/mediumalltest
//
// Each check prints PASS, or GAP with what desktop does and what the iPad code does now. Exit 0 when every check that
// is not a known gap passes; exit 1 on any unexpected result.

let here = URL(fileURLWithPath: CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "build/medium-all/test")
let fm = FileManager.default
try? fm.removeItem(at: here)
try fm.createDirectory(at: here, withIntermediateDirectories: true)

var passed = 0, gaps: [String] = [], unexpected: [String] = []
func check(_ name: String, _ ok: Bool, gap: Bool = false, _ detail: @autoclosure () -> String = "") {
    if ok { passed += 1; print("PASS  \(name)") }
    else if gap { gaps.append(name); print("GAP   \(name)  — \(detail())") }
    else { unexpected.append(name); print("FAIL  \(name)  — \(detail())") }
    fflush(stdout)
}

func write(_ u: URL, _ s: String) throws {
    try fm.createDirectory(at: u.deletingLastPathComponent(), withIntermediateDirectories: true)
    try Data(s.utf8).write(to: u)
}
func sparse(_ u: URL, _ n: Int64) throws {
    try fm.createDirectory(at: u.deletingLastPathComponent(), withIntermediateDirectories: true)
    fm.createFile(atPath: u.path, contents: nil)
    let h = try FileHandle(forWritingTo: u); try h.truncate(atOffset: UInt64(n)); try h.close()
}

/// A library folder shaped like a pack: pack.json, a catalog, a map file; optional state map-set.json.
func library(_ name: String, pack: String, map: String, stateMap: String? = nil, revision: String? = nil) throws -> URL {
    let root = here.appendingPathComponent(name).appendingPathComponent("LastbookData")
    var pj = "{\"name\": \"\(pack)\", \"size\": \"\(pack)\", \"map\": \"\(map)\""
    if let revision { pj += ", \"content_revision\": \"\(revision)\"" }
    try write(root.appendingPathComponent("pack.json"), pj + "}")
    try write(root.appendingPathComponent("library-data/catalog.json"), "[]")
    try write(root.appendingPathComponent("derived/geo/map.sqlite"), "map of \(map)")
    if let stateMap {
        let n = try fm.attributesOfItem(atPath: root.appendingPathComponent("derived/geo/map.sqlite").path)[.size] as! Int
        try write(root.appendingPathComponent("map-set.json"), "{\"name\": \"\(stateMap)\", \"files\": {\"derived/geo/map.sqlite\": \(n)}}")
    }
    return root
}

/// Street addresses for a state, as AddressInstall.installed accepts them (sparse file at the listed size + receipt).
func addAddresses(_ root: URL, _ st: String) throws {
    let e = InstallCatalog.entry(.addresses, st)!
    try sparse(root.appendingPathComponent("derived/geo/addresses/\(st).sqlite"), e.installedBytes!)
    let files = e.files.map { "\"\($0.name)\": \"\($0.sha256)\"" }.joined(separator: ", ")
    try write(root.appendingPathComponent("derived/geo/addresses/\(st).json"), "{\"files\": {\(files)}}")
}

func env(_ root: URL?, needsH264: Bool = false, av1Missing: Int = 0, free: Int64? = 1 << 40) -> InstallPlan.Env {
    InstallPlan.Env(root: root, packTarget: here.appendingPathComponent("target/LastbookData"), needsH264: needsH264,
                    av1Missing: av1Missing, ram: 16 << 30, aiRuntime: true, free: free)
}
func item(_ p: Plan, _ kind: PlanItem.Kind) -> PlanItem? { p.items.first { $0.kind == kind } }
func gb(_ n: Int64) -> String { String(format: "%.1f GB", Double(n) / 1e9) }

// ---------------------------------------------------------------- catalog --
print("== catalog (bundled manifest-v1)")
let med = InstallCatalog.entry(.pack, "medium"), all = InstallCatalog.entry(.pack, "all")
check("catalog lists Medium (available, 1 file)", med?.available == true && med?.files.count == 1, "\(String(describing: med))")
check("catalog lists All (available, 1 file)", all?.available == true && all?.files.count == 1, "\(String(describing: all))")
print("      Medium: download \(gb(med?.downloadBytes ?? 0)), installed \(gb(med?.installedBytes ?? 0))")
print("      All:    download \(gb(all?.downloadBytes ?? 0)), installed \(gb(all?.installedBytes ?? 0))")
check("video copies listed for Medium", InstallCatalog.entry(.videoCopies, "medium") != nil,
      "InstallCatalog.videoCopies has only \"small\"; Medium's sidecar is not built/published yet")
check("video copies listed for All", InstallCatalog.entry(.videoCopies, "all") != nil,
      "InstallCatalog.videoCopies has only \"small\"")

// ---------------------------------------------------------------- plans --
let medium = try library("medium", pack: "medium", map: "CA")
let allLib = try library("all", pack: "all", map: "us")
print("== Medium installed (built-in California map, no map-set.json, as the real pack)")
check("Medium's map reads as CA", MapInstall.mapName(medium) == "CA", "mapName = \(MapInstall.mapName(medium))")
do {
    let p = InstallPlan.make(state: "CA", wantAI: false, env: env(medium))
    check("library item: Medium kept (installed)", item(p, .pack)?.status == .installed, "\(String(describing: item(p, .pack)?.status))")
    check("state CA on Medium: no map download (desktop answers 'nothing')", item(p, .map)?.status == .installed,
          "map item is \(String(describing: item(p, .map)?.status)) for \(gb(item(p, .map)?.downloadBytes ?? 0)): InstallPlan needs checkMap (map-set.json), which a pack's own map has not")
    check("state CA on Medium: CA addresses to download", item(p, .addresses)?.status == .toDownload, "\(String(describing: item(p, .addresses)?.status))")
}
do {
    let p = InstallPlan.make(state: "TX", wantAI: false, env: env(medium))
    check("state TX on Medium: TX map to download, required (replaces CA)", item(p, .map)?.status == .toDownload && item(p, .map)?.required == true,
          "\(String(describing: item(p, .map)))")
    check("state TX on Medium: plan says the CA map goes", item(p, .map)?.note?.contains("California") == true,
          "no note; desktop shows the pack's own map and that choosing a state replaces it")
}
do {
    try addAddresses(medium, "CA")
    let p = InstallPlan.make(state: "CA", wantAI: false, env: env(medium))
    check("Medium + CA addresses installed: complete", p.complete,
          "complete = \(p.complete): the CA map item is never 'installed' (see above), so Medium can't finish without re-downloading CA")
}

print("== All installed (whole-US map)")
check("All's map reads as us", MapInstall.mapName(allLib) == "us")
do {
    let p = InstallPlan.make(state: "TX", wantAI: false, env: env(allLib))
    let m = item(p, .map)
    check("state TX on All: no state map needed (desktop: All needs no state map)", m == nil || m?.status == .installed || m?.required == false,
          "map item \(String(describing: m?.status)), required \(String(describing: m?.required)): installing it would REPLACE All's whole-US map with Texas only")
    check("state TX on All: TX addresses to download", item(p, .addresses)?.status == .toDownload, "\(String(describing: item(p, .addresses)?.status))")
    try addAddresses(allLib, "TX")
    let q = InstallPlan.make(state: "TX", wantAI: false, env: env(allLib))
    check("All + TX addresses installed: complete", q.complete, "complete = \(q.complete) (blocked by the TX map item)")
}

print("== A state map zip chosen in Files for All")
do {
    let src = here.appendingPathComponent("mapzip-src")
    try write(src.appendingPathComponent("map-set.json"), "{\"name\": \"TX\", \"files\": {\"derived/geo/socal-cells.json\": 2}}")
    try write(src.appendingPathComponent("derived/geo/socal-cells.json"), "[]")
    let zip = here.appendingPathComponent("Lastbook-Map-TX-tiny.zip")
    let pr = Process(); pr.executableURL = URL(fileURLWithPath: "/usr/bin/zip"); pr.currentDirectoryURL = src
    pr.arguments = ["-qr", zip.path, "map-set.json", "derived"]; try pr.run(); pr.waitUntilExit()
    Library.shared.useForTesting(allLib)
    let settings = here.appendingPathComponent("settings-all")
    var asked = false
    do { _ = try Installer.install(file: zip, state: "TX", allowUnlisted: true, settings: settings) }
    catch InstallError.needsConfirmation { asked = true } catch { print("      \(error)") }
    check("map zip onto All: asks before replacing the whole-US map (nothing changed)", asked && MapInstall.mapName(allLib) == "us",
          "asked \(asked), map \(MapInstall.mapName(allLib))")
}

print("== H.264 copies on Medium / All (iPad without AV1)")
do {
    let p = InstallPlan.make(state: "TX", wantAI: false, env: env(medium, needsH264: true, av1Missing: 279))
    let v = item(p, .videoCopies)
    var why = ""
    if case .unavailable(let w)? = v?.status { why = w }
    check("Medium copies: honest 'not available' naming the 279 videos, not required", why.contains("279") && v?.required == false,
          "\(String(describing: v))")
    check("Medium copies item is per pack (videoCopies:medium)", v?.id == "videoCopies:medium", "id is \(v?.id ?? "-"): with no catalog entry the id falls back to InstallPlan.packID")
}

print("== Choosing Medium or All for a new install")
do {
    let d = InstallPlan.make(state: "TX", wantAI: false, env: env(nil))
    check("a new install defaults to Small", item(d, .pack)?.id == "pack:small", "\(String(describing: item(d, .pack)?.id))")
    let p = InstallPlan.make(pack: "medium", state: "TX", wantAI: false, env: env(nil))
    check("a new install can choose Medium or All", item(p, .pack)?.id == "pack:medium" && item(p, .pack)?.status == .toDownload,
          "\(String(describing: item(p, .pack)))")
    let c = InstallPlan.make(pack: "medium", state: "CA", wantAI: false, env: env(nil))
    check("new Medium + CA: the CA map comes with Medium (nothing to fetch for it)", { if case .included? = item(c, .map)?.status { return true }; return false }(),
          "\(String(describing: item(c, .map)?.status))")
    let u = InstallPlan.make(pack: "all", state: "TX", wantAI: false, env: env(nil))
    check("new All + TX: whole-US map comes with All, TX addresses planned, no state map download",
          item(u, .map)?.id == "map:us" && item(u, .addresses)?.status == .toDownload && !u.toDo.contains { $0.kind == .map },
          "\(u.items.map { "\($0.id) \($0.status)" })")
    var tooBig = u; tooBig.capacity = 256_000_000_000
    check("All on a 256 GB iPad: says it can't fit even when empty", tooBig.tooBigForDevice && tooBig.blockers.contains { $0.contains("can’t fit on this iPad even if it were empty") },
          "\(tooBig.blockers)")
    var fine = u; fine.capacity = 2_000_000_000_000
    check("All on a 2 TB iPad: no capacity blocker", !fine.tooBigForDevice)
}

print("== Space for a Medium / All download (Plan.spaceNeeded arithmetic, real catalog sizes)")
for e in [med, all].compactMap({ $0 }) {
    let it = PlanItem(id: "pack:\(e.id)", kind: .pack, title: e.title, downloadBytes: e.downloadBytes, installedBytes: e.installedBytes ?? 0,
                      partialBytes: 0, status: .toDownload, required: true, note: nil, entry: e)
    let p = Plan(state: "TX", items: [it], free: nil, margin: 512 << 20)
    let want = e.downloadBytes + (e.installedBytes ?? 0) + (512 << 20)
    check("\(e.title): space needed = zip + unpacked + margin (\(gb(p.spaceNeeded)))", p.spaceNeeded == want, "\(p.spaceNeeded) vs \(want)")
    // Usable space after iPadOS (about 12 GB) and nothing else on the iPad.
    let fits = [256, 512, 1024, 2048].filter { Int64($0) * 1_000_000_000 - 12_000_000_000 >= p.spaceNeeded }
    print("      \(e.title) fits on an otherwise empty iPad of: \(fits.isEmpty ? "none" : fits.map { "\($0) GB" }.joined(separator: ", "))")
}

func makeAddressZip(_ id: String, payload: String, withTopFolder: Bool = false) throws -> URL {
    let src = here.appendingPathComponent("addrzip-\(id)-src")
    try? fm.removeItem(at: src)
    let rel = withTopFolder ? "LastbookData/derived/geo/addresses/\(id).sqlite" : "derived/geo/addresses/\(id).sqlite"
    try write(src.appendingPathComponent(rel), payload)
    let zip = here.appendingPathComponent("Lastbook-Addresses-\(id)-fixture.zip")
    try? fm.removeItem(at: zip)
    let pr = Process(); pr.executableURL = URL(fileURLWithPath: "/usr/bin/zip"); pr.currentDirectoryURL = src
    pr.arguments = ["-qr", zip.path, withTopFolder ? "LastbookData" : "derived"]; try pr.run(); pr.waitUntilExit()
    guard pr.terminationStatus == 0 else { throw InstallError.damaged("zip failed for \(id)") }
    return zip
}

print("== Upgrading Small (with a TX state map, addresses, H.264 copies) to a tiny fake Medium zip")
do {
    let small = try library("upgrade", pack: "small", map: "base", stateMap: "TX", revision: "2026-11-13-small-v2")
    try addAddresses(small, "TX")
    let berlinPayload = "DE-BE regional address index fixture"
    let berlinReceipt = ["Lastbook-Addresses-DE-BE.zip": String(repeating: "d", count: 64)]
    let berlinZip = try makeAddressZip("DE-BE", payload: berlinPayload)
    try AddressInstall.install(zip: berlinZip, root: small, id: "DE-BE", installedBytes: Int64(berlinPayload.utf8.count), receipt: berlinReceipt)
    try write(small.appendingPathComponent("derived/video-compat/h264-v1/manifest.json"), "{\"version\": \"h264-v1\", \"items\": {}}")
    let src = here.appendingPathComponent("zip-src")
    let fake = try library("zip-src-tmp", pack: "medium", map: "CA")
    try fm.createDirectory(at: src, withIntermediateDirectories: true)
    try fm.moveItem(at: fake, to: src.appendingPathComponent("LastbookData"))
    let zip = here.appendingPathComponent("Lastbook-Medium-fake.zip")
    let pr = Process(); pr.executableURL = URL(fileURLWithPath: "/usr/bin/zip"); pr.currentDirectoryURL = src
    pr.arguments = ["-qr", zip.path, "LastbookData"]; try pr.run(); pr.waitUntilExit()
    let settings = here.appendingPathComponent("settings"); try fm.createDirectory(at: settings, withIntermediateDirectories: true)
    let s = try PackInstall.stage(zip: zip, target: small, entry: med, includeVideoCopies: true)
    check("fake Medium zip stages (pack.json shape, catalog entry with no revision)", s.pack == "medium", "\(s.pack)")
    let out = try PackInstall.activate(s, settings: settings)
    var oldLib: URL? = nil
    if case .switched(let o) = out { oldLib = o; check("switched to Medium", true) } else { check("switched to Medium", false, "\(out)") }
    check("after upgrade: map is Medium's CA (desktop also copies a state map only on a same-pack refresh)", MapInstall.mapName(small) == "CA",
          MapInstall.mapName(small))
    check("after upgrade: TX addresses carried over", AddressInstall.installed(root: small).contains("TX"), "\(AddressInstall.installed(root: small))")
    let upgradedAddrs = ((try? fm.contentsOfDirectory(atPath: small.appendingPathComponent("derived/geo/addresses").path)) ?? []).sorted()
    let upgradedBerlin = try? String(contentsOf: small.appendingPathComponent("derived/geo/addresses/DE-BE.sqlite"), encoding: .utf8)
    let upgradedBerlinReceipt = ZipInstall.readJSON(small.appendingPathComponent("derived/geo/addresses/DE-BE.json"))?["files"] as? [String: String]
    let oldLeftovers = oldLib.map { ((try? fm.contentsOfDirectory(atPath: $0.appendingPathComponent("derived/geo/addresses").path)) ?? []).sorted() } ?? ["missing"]
    check("after upgrade: DE-BE regional addresses carried over with TX",
          upgradedAddrs == ["DE-BE.json", "DE-BE.sqlite", "TX.json", "TX.sqlite"]
              && AddressInstall.present(root: small) == ["DE-BE", "TX"]
              && upgradedBerlin == berlinPayload && upgradedBerlinReceipt == berlinReceipt && oldLeftovers.isEmpty,
          "new=\(upgradedAddrs) present=\(AddressInstall.present(root: small)) old=\(oldLeftovers)")
    check("after upgrade: H.264 copies folder carried over (Small's 21 copies match Medium's paths)",
          fm.fileExists(atPath: small.appendingPathComponent("derived/video-compat/h264-v1/manifest.json").path))
    let p = InstallPlan.make(state: "TX", wantAI: false, env: env(small))
    check("after upgrade with state TX: the plan fetches the TX map again", item(p, .map)?.status == .toDownload, "\(String(describing: item(p, .map)?.status))")
    PackInstall.cleanupAfterOpen(target: small, settings: settings)
}

print("== Regional address-index IDs (#486 parity)")
do {
    let dummySHA = String(repeating: "a", count: 64)
    func manifestJSON(addrIDs: [String], mapID: String = "CA") throws -> Data {
        let addrEntries: [[String: Any]] = addrIDs.enumerated().map { i, id in
            [
                "id": id, "title": id, "available": true, "installed_bytes": 200,
                "files": [["name": "Lastbook-Addresses-fixture-\(i).zip",
                           "url": "https://downloads.lastbook.org/addresses/Lastbook-Addresses-fixture-\(i).zip",
                           "size": 100, "sha256": dummySHA]],
            ]
        }
        let mapEntry: [String: Any] = [
            "id": mapID, "title": mapID, "available": true, "installed_bytes": 200,
            "files": [["name": "Lastbook-Map-fixture.zip",
                       "url": "https://downloads.lastbook.org/maps/Lastbook-Map-fixture.zip",
                       "size": 100, "sha256": dummySHA]],
        ]
        return try JSONSerialization.data(withJSONObject: [
            "version": 1, "packs": [], "maps": [mapEntry], "address_indexes": addrEntries, "models": [],
        ])
    }

    let accepted = ["CA", "DE-BE", "NL-FL", "PT-20", "PT-20w", "ES-CT", "CA-ON", "GB-LON", "TR-34", "FR-2A",
                    "DE-" + String(repeating: "x", count: 48)]
    let acceptedFailures = accepted.filter { id in
        guard InstallCatalog.isAddressIndexID(id),
              let parsed = try? InstallCatalog.parse(manifestJSON(addrIDs: [id])) else { return true }
        return parsed.filter { $0.kind == .addresses }.map(\.id) != [id]
    }
    check("InstallCatalog.parse accepts valid US and regional address-index IDs (\(accepted.count) cases)",
          acceptedFailures.isEmpty, "rejected unexpectedly: \(acceptedFailures)")

    let refused = ["de-be", "De-BE", "D", "DEU", "DEU-BE", "DE-", "DE-BE-", "DE-B-E", "DE_BE", "DE BE",
                   "DE-BE.x", "DE-BE/x", "../DE-BE", "DE-BE\n", "DE-" + String(repeating: "x", count: 49), "ÄÖ"]
    let refusedFailures = refused.filter { id in
        InstallCatalog.isAddressIndexID(id) || ((try? InstallCatalog.parse(manifestJSON(addrIDs: [id]))) != nil)
    }
    check("InstallCatalog.parse rejects invalid address-index IDs (\(refused.count) cases)",
          refusedFailures.isEmpty, "accepted unexpectedly: \(refusedFailures)")

    let euAtParsed = try InstallCatalog.parse(manifestJSON(addrIDs: ["CA"], mapID: "eu-at"))
    check("InstallCatalog.parse still accepts eu-at as a map ID",
          euAtParsed?.contains { $0.kind == .map && $0.id == "eu-at" } == true, "\(String(describing: euAtParsed))")

    check("InstallCatalog.parse rejects case-only duplicate address-index IDs (PT-20w + PT-20W)",
          try InstallCatalog.parse(manifestJSON(addrIDs: ["PT-20w", "PT-20W"])) == nil)
    check("InstallCatalog.parse rejects exact duplicate address-index IDs (CA + CA)",
          try InstallCatalog.parse(manifestJSON(addrIDs: ["CA", "CA"])) == nil)

    // Real bundled InstallCatalogData.json + regional entries appended
    let baseline = InstallCatalog.parse(Data(InstallCatalogData.json.utf8)) ?? []
    var bundledObj = try JSONSerialization.jsonObject(with: Data(InstallCatalogData.json.utf8)) as! [String: Any]
    var bundledAddrs = bundledObj["address_indexes"] as! [[String: Any]]
    for (id, title) in [("DE-BE", "Berlin"), ("NL-FL", "Flevoland"), ("PT-20w", "Azores")] {
        bundledAddrs.append([
            "id": id, "title": title, "available": true, "installed_bytes": 1024,
            "files": [["name": "Lastbook-Addresses-\(id).zip",
                       "url": "https://downloads.lastbook.org/addresses/2026-12-01.0/Lastbook-Addresses-\(id).zip",
                       "size": 512, "sha256": dummySHA]],
        ])
    }
    bundledObj["address_indexes"] = bundledAddrs
    let extended = InstallCatalog.parse(try JSONSerialization.data(withJSONObject: bundledObj))
    let basePacks = baseline.filter { $0.kind == .pack }, extPacks = extended?.filter { $0.kind == .pack } ?? []
    let baseMaps = baseline.filter { $0.kind == .map }, extMaps = extended?.filter { $0.kind == .map } ?? []
    let baseModels = baseline.filter { $0.kind == .model }, extModels = extended?.filter { $0.kind == .model } ?? []
    let baseAddrCount = baseline.filter { $0.kind == .addresses }.count
    let extAddrIDs = extended?.filter { $0.kind == .addresses }.map(\.id) ?? []
    check("InstallCatalog.parse parses bundled InstallCatalogData.json with DE-BE, NL-FL, PT-20w appended",
          extended != nil && extPacks == basePacks && extMaps == baseMaps && extModels == baseModels
              && extAddrIDs.count == baseAddrCount + 3
              && ["DE-BE", "NL-FL", "PT-20w"].allSatisfy { extAddrIDs.contains($0) },
          "packs \(extPacks.count)/\(basePacks.count), maps \(extMaps.count)/\(baseMaps.count), models \(extModels.count)/\(baseModels.count), addrs \(extAddrIDs.count)/\(baseAddrCount + 3)")

    // AddressInstall.install for DE-BE and PT-20w + refusal of invalid IDs
    let addrRoot = try library("addr-regional", pack: "small", map: "base")
    let dePayload = "DE-BE fixture sqlite bytes"
    let ptPayload = "PT-20w fixture sqlite bytes"
    let deZip = try makeAddressZip("DE-BE", payload: dePayload, withTopFolder: false)
    let ptZip = try makeAddressZip("PT-20w", payload: ptPayload, withTopFolder: true)
    let deKind = try Installer.kind(of: ZipReader(url: deZip))
    let ptKind = try Installer.kind(of: ZipReader(url: ptZip))
    check("Installer.kind(of:) recognises DE-BE and PT-20w with exact spelling",
          deKind?.0 == .addresses && deKind?.1 == "DE-BE" && ptKind?.0 == .addresses && ptKind?.1 == "PT-20w",
          "de=\(String(describing: deKind)), pt=\(String(describing: ptKind))")

    let deRec = ["Lastbook-Addresses-DE-BE.zip": String(repeating: "b", count: 64)]
    let ptRec = ["Lastbook-Addresses-PT-20w.zip": String(repeating: "c", count: 64)]
    try AddressInstall.install(zip: deZip, root: addrRoot, id: "DE-BE", installedBytes: Int64(dePayload.utf8.count), receipt: deRec)
    try AddressInstall.install(zip: ptZip, root: addrRoot, id: "PT-20w", installedBytes: Int64(ptPayload.utf8.count), receipt: ptRec)
    let installedNames = ((try? fm.contentsOfDirectory(atPath: addrRoot.appendingPathComponent("derived/geo/addresses").path)) ?? []).sorted()
    let gotDE = try? String(contentsOf: addrRoot.appendingPathComponent("derived/geo/addresses/DE-BE.sqlite"), encoding: .utf8)
    let gotPT = try? String(contentsOf: addrRoot.appendingPathComponent("derived/geo/addresses/PT-20w.sqlite"), encoding: .utf8)
    let gotDERec = ZipInstall.readJSON(addrRoot.appendingPathComponent("derived/geo/addresses/DE-BE.json"))?["files"] as? [String: String]
    let gotPTRec = ZipInstall.readJSON(addrRoot.appendingPathComponent("derived/geo/addresses/PT-20w.json"))?["files"] as? [String: String]
    check("AddressInstall.install writes DE-BE and PT-20w under their exact filenames and receipts",
          installedNames == ["DE-BE.json", "DE-BE.sqlite", "PT-20w.json", "PT-20w.sqlite"]
              && AddressInstall.present(root: addrRoot) == ["DE-BE", "PT-20w"]
              && gotDE == dePayload && gotPT == ptPayload && gotDERec == deRec && gotPTRec == ptRec,
          "files=\(installedNames) present=\(AddressInstall.present(root: addrRoot))")

    var invalidRefusedOK = true
    var invalidDetail = ""
    for bad in ["de-be", "DEU", "../DE-BE"] {
        do {
            _ = try AddressInstall.install(zip: deZip, root: addrRoot, id: bad, installedBytes: nil, receipt: nil)
            invalidRefusedOK = false; invalidDetail += "\(bad): did not throw; "
        } catch InstallError.refused(let msg) {
            if !msg.contains("not a valid address-index id") {
                invalidRefusedOK = false; invalidDetail += "\(bad): wrong message '\(msg)'; "
            }
        } catch {
            invalidRefusedOK = false; invalidDetail += "\(bad): unexpected error \(error); "
        }
    }
    check("AddressInstall.install refuses invalid IDs (de-be, DEU, ../DE-BE)", invalidRefusedOK, invalidDetail)

    // PackInstall.carryOver moves only valid address-index .sqlite/.json files
    let coOld = here.appendingPathComponent("carryover-old"), coNew = here.appendingPathComponent("carryover-new")
    try fm.createDirectory(at: coOld.appendingPathComponent("derived/geo/addresses"), withIntermediateDirectories: true)
    try fm.createDirectory(at: coNew, withIntermediateDirectories: true)
    let carried = ["CA.sqlite", "CA.json", "DE-BE.sqlite", "DE-BE.json", "PT-20w.sqlite", "TR-34.json"]
    let left = ["de-nw.sqlite", "DE-BE.sqlite-wal", "DE.BE.sqlite", "DE-.sqlite", "ES-CT.txt", "notes.json", "DEU.sqlite"]
    for name in carried + left {
        try write(coOld.appendingPathComponent("derived/geo/addresses/\(name)"), name)
    }
    PackInstall.carryOver(coOld, coNew)
    let movedNames = ((try? fm.contentsOfDirectory(atPath: coNew.appendingPathComponent("derived/geo/addresses").path)) ?? []).sorted()
    let leftNames = ((try? fm.contentsOfDirectory(atPath: coOld.appendingPathComponent("derived/geo/addresses").path)) ?? []).sorted()
    let movedContentsOK = carried.allSatisfy {
        (try? String(contentsOf: coNew.appendingPathComponent("derived/geo/addresses/\($0)"), encoding: .utf8)) == $0
    }
    check("PackInstall.carryOver moves valid regional and US address files and leaves others behind",
          movedNames == carried.sorted() && leftNames == left.sorted() && movedContentsOK,
          "moved=\(movedNames) left=\(leftNames)")
}

print("== Carry-over pair integrity (#486 10ea5bf / #754 review)")
do {
    func setMtimeNs(_ u: URL, _ ns: Int64) throws {
        let sec = Int(ns / 1_000_000_000), nsec = Int(ns % 1_000_000_000)
        var times = [timespec(tv_sec: sec, tv_nsec: nsec), timespec(tv_sec: sec, tv_nsec: nsec)]
        guard utimensat(AT_FDCWD, u.path, &times, 0) == 0 else {
            throw CocoaError(.fileWriteUnknown, userInfo: [NSFilePathErrorKey: u.path])
        }
    }
    func backdate(_ u: URL) throws {
        let hourAgoSec = Int64(Date().timeIntervalSince1970) - 3600
        try setMtimeNs(u, hourAgoSec * 1_000_000_000 + 123_456_789)
    }
    func writeSized(_ u: URL, prefix: String, size: Int64, backdated: Bool = true) throws {
        try fm.createDirectory(at: u.deletingLastPathComponent(), withIntermediateDirectories: true)
        fm.createFile(atPath: u.path, contents: nil)
        let h = try FileHandle(forWritingTo: u)
        try h.write(contentsOf: Data(prefix.utf8))
        try h.truncate(atOffset: UInt64(size))
        try h.close()
        if backdated { try backdate(u) }
    }
    func overwriteInPlace(_ u: URL, prefix: String, keepMtimeNs: Int64) throws {
        let h = try FileHandle(forWritingTo: u)
        try h.seek(toOffset: 0)
        try h.write(contentsOf: Data(prefix.utf8))
        try h.close()
        try setMtimeNs(u, keepMtimeNs)
    }
    func readPrefix(_ u: URL, count: Int) -> String? {
        guard let h = try? FileHandle(forReadingFrom: u) else { return nil }
        defer { try? h.close() }
        guard let d = try? h.read(upToCount: count) else { return nil }
        return String(data: d, encoding: .utf8)
    }
    func addrNames(_ root: URL) -> [String] {
        ((try? fm.contentsOfDirectory(atPath: root.appendingPathComponent("derived/geo/addresses").path)) ?? []).sorted()
    }
    struct PairSpec {
        let id: String
        let size: Int64
        let receiptFiles: [String: String]
        let receiptJSON: String
        let altReceiptJSON: String
    }
    func pairSpec(_ id: String) -> PairSpec {
        if let e = InstallCatalog.entry(.addresses, id), let sz = e.installedBytes, let f = e.files.first {
            let files = Dictionary(uniqueKeysWithValues: e.files.map { ($0.name, $0.sha256) })
            let json = "{\"files\": {\"\(f.name)\": \"\(f.sha256)\"}}"
            let flipped = (f.sha256.first == "0" ? "1" : "0") + f.sha256.dropFirst()
            let alt = "{\"files\": {\"\(f.name)\": \"\(flipped)\"}}"
            return PairSpec(id: id, size: sz, receiptFiles: files, receiptJSON: json, altReceiptJSON: alt)
        }
        let sha = String(repeating: "e", count: 64)
        let altSha = "f" + String(repeating: "e", count: 63)
        let name = "Lastbook-Addresses-\(id).zip"
        return PairSpec(id: id, size: 4096, receiptFiles: [name: sha],
                        receiptJSON: "{\"files\": {\"\(name)\": \"\(sha)\"}}",
                        altReceiptJSON: "{\"files\": {\"\(name)\": \"\(altSha)\"}}")
    }
    func isCertified(_ root: URL, _ spec: PairSpec) -> Bool {
        if InstallCatalog.entry(.addresses, spec.id) != nil {
            return AddressInstall.installed(root: root).contains(spec.id)
        }
        let p = root.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite")
        guard ZipInstall.size(p) == spec.size,
              let r = ZipInstall.readJSON(root.appendingPathComponent("derived/geo/addresses/\(spec.id).json"))?["files"] as? [String: String]
        else { return false }
        return r == spec.receiptFiles
    }
    func makeUpgradeFixture(_ name: String) throws -> (target: URL, staged: PackInstall.Staged, settings: URL) {
        let base = here.appendingPathComponent("pi-\(name)")
        try? fm.removeItem(at: base)
        let target = base.appendingPathComponent("LastbookData")
        try write(target.appendingPathComponent("pack.json"), "{\"name\": \"small\", \"size\": \"small\", \"map\": \"base\"}")
        try write(target.appendingPathComponent("library-data/catalog.json"), "[]")
        try write(target.appendingPathComponent("derived/geo/map.sqlite"), "map of base")
        let work = ZipInstall.workFolder(target)
        let newLib = work.appendingPathComponent("unpack/LastbookData")
        try write(newLib.appendingPathComponent("pack.json"), "{\"name\": \"medium\", \"size\": \"medium\", \"map\": \"CA\"}")
        try write(newLib.appendingPathComponent("library-data/catalog.json"), "[]")
        try write(newLib.appendingPathComponent("derived/geo/map.sqlite"), "map of CA")
        let settings = base.appendingPathComponent("settings")
        try fm.createDirectory(at: settings, withIntermediateDirectories: true)
        let staged = PackInstall.Staged(target: target, work: work, newLib: newLib, pack: "medium", bytes: 100, skippedVideoCopies: false)
        return (target, staged, settings)
    }

    let pairSpecs = [pairSpec("CA"), pairSpec("DE-BE")]
    let origPrefix = "orig-idx", otherPrefix = "other-ix"

    // 1. Stray receipt in new + complete matching pair in old (backdated and freshly written)
    do {
        var ok = true, detail = ""
        for spec in pairSpecs {
            for backdated in [true, false] {
                let tag = "stray-\(spec.id)-\(backdated)"
                let old = try library("\(tag)-old", pack: "small", map: "base")
                let new = try library("\(tag)-new", pack: "medium", map: "CA")
                try writeSized(old.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), prefix: origPrefix, size: spec.size, backdated: backdated)
                try write(old.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), spec.receiptJSON)
                try write(new.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), spec.altReceiptJSON)
                PackInstall.carryOver(old, new)
                let oldF = addrNames(old), newF = addrNames(new)
                let gotPrefix = readPrefix(new.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), count: origPrefix.count)
                let gotRec = ZipInstall.readJSON(new.appendingPathComponent("derived/geo/addresses/\(spec.id).json"))?["files"] as? [String: String]
                if oldF != [] || newF != ["\(spec.id).json", "\(spec.id).sqlite"] || gotPrefix != origPrefix || gotRec != spec.receiptFiles || !isCertified(new, spec) {
                    ok = false; detail += "\(tag): old=\(oldF) new=\(newF) prefix=\(gotPrefix ?? "nil") cert=\(isCertified(new, spec)); "
                }
            }
        }
        check("carryOver replaces stray receipt in new with old's matching pair (CA and DE-BE)", ok, detail)
    }

    // 2. Existing .sqlite in new + complete pair in old -> both sides stay intact
    do {
        var ok = true, detail = ""
        for spec in pairSpecs {
            let tag = "dest-sqlite-\(spec.id)"
            let old = try library("\(tag)-old", pack: "small", map: "base")
            let new = try library("\(tag)-new", pack: "medium", map: "CA")
            try writeSized(old.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), prefix: origPrefix, size: spec.size)
            try write(old.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), spec.receiptJSON)
            try writeSized(new.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), prefix: otherPrefix, size: spec.size)
            PackInstall.carryOver(old, new)
            let oldF = addrNames(old), newF = addrNames(new)
            let oldPfx = readPrefix(old.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), count: origPrefix.count)
            let newPfx = readPrefix(new.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), count: otherPrefix.count)
            if oldF != ["\(spec.id).json", "\(spec.id).sqlite"] || newF != ["\(spec.id).sqlite"] || oldPfx != origPrefix || newPfx != otherPrefix || isCertified(new, spec) {
                ok = false; detail += "\(tag): old=\(oldF) new=\(newF); "
            }
        }
        check("carryOver leaves old pair intact when new already has .sqlite (CA and DE-BE)", ok, detail)
    }

    // 3. Unrecorded orphan halves in both directions -> never joined, never certified
    do {
        var ok = true, detail = ""
        for spec in pairSpecs {
            // 3a: old has receipt only, new has unrelated same-size index only
            let aOld = try library("orphan-a-\(spec.id)-old", pack: "small", map: "base")
            let aNew = try library("orphan-a-\(spec.id)-new", pack: "medium", map: "CA")
            try write(aOld.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), spec.receiptJSON)
            try writeSized(aNew.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), prefix: otherPrefix, size: spec.size)
            PackInstall.carryOver(aOld, aNew)
            if addrNames(aOld) != ["\(spec.id).json"] || addrNames(aNew) != ["\(spec.id).sqlite"]
                || isCertified(aOld, spec) || isCertified(aNew, spec) {
                ok = false; detail += "a-\(spec.id): old=\(addrNames(aOld)) new=\(addrNames(aNew)); "
            }
            // 3b: old has unrelated same-size index only, new has receipt only
            let bOld = try library("orphan-b-\(spec.id)-old", pack: "small", map: "base")
            let bNew = try library("orphan-b-\(spec.id)-new", pack: "medium", map: "CA")
            try writeSized(bOld.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), prefix: otherPrefix, size: spec.size)
            try write(bNew.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), spec.receiptJSON)
            PackInstall.carryOver(bOld, bNew)
            if addrNames(bOld) != ["\(spec.id).sqlite"] || addrNames(bNew) != ["\(spec.id).json"]
                || isCertified(bOld, spec) || isCertified(bNew, spec) {
                ok = false; detail += "b-\(spec.id): old=\(addrNames(bOld)) new=\(addrNames(bNew)); "
            }
        }
        check("carryOver never joins unrecorded orphan halves in either direction (CA and DE-BE)", ok, detail)
    }

    // 4. Partial move failure (move #2 .sqlite fails after .json moved): direct carryOver + undo-fail + activate rollback
    do {
        var ok = true, detail = ""
        for spec in pairSpecs {
            for withStray in [false, true] {
                let tag = "partial-\(spec.id)-\(withStray)"
                let old = try library("\(tag)-old", pack: "small", map: "base")
                let new = try library("\(tag)-new", pack: "medium", map: "CA")
                try writeSized(old.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), prefix: origPrefix, size: spec.size)
                try write(old.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), spec.receiptJSON)
                if withStray {
                    try write(new.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), spec.altReceiptJSON)
                }
                PackInstall.testCarryMove = { from, to in
                    if from.lastPathComponent.hasSuffix(".sqlite") { throw CocoaError(.fileWriteNoPermission) }
                    try ZipInstall.move(from, to)
                }
                defer { PackInstall.testCarryMove = nil }
                PackInstall.carryOver(old, new)
                let oldF = addrNames(old), newF = addrNames(new)
                let expectedNew = withStray ? ["\(spec.id).json"] : []
                let strayRestored = !withStray || ((try? String(contentsOf: new.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), encoding: .utf8)) == spec.altReceiptJSON)
                let origRecOK = (try? String(contentsOf: old.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), encoding: .utf8)) == spec.receiptJSON
                if oldF != ["\(spec.id).json", "\(spec.id).sqlite"] || newF != expectedNew || !strayRestored || !origRecOK || !isCertified(old, spec) {
                    ok = false; detail += "\(tag): old=\(oldF) new=\(newF) strayOK=\(strayRestored); "
                }
            }
        }
        // If undoing .json ALSO fails, .carry stays beside dest .json so recovery knows they belong together.
        do {
            let spec = pairSpecs[1]
            let old = try library("partial-undofail-old", pack: "small", map: "base")
            let new = try library("partial-undofail-new", pack: "medium", map: "CA")
            try writeSized(old.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), prefix: origPrefix, size: spec.size)
            try write(old.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), spec.receiptJSON)
            var jsonMoves = 0
            PackInstall.testCarryMove = { from, to in
                if from.lastPathComponent.hasSuffix(".sqlite") { throw CocoaError(.fileWriteNoPermission) }
                if from.lastPathComponent.hasSuffix(".json") {
                    jsonMoves += 1
                    if jsonMoves > 1 { throw CocoaError(.fileWriteNoPermission) }
                }
                try ZipInstall.move(from, to)
            }
            defer { PackInstall.testCarryMove = nil }
            PackInstall.carryOver(old, new)
            if addrNames(old) != ["\(spec.id).sqlite"] || addrNames(new) != ["\(spec.id).carry", "\(spec.id).json"] {
                ok = false; detail += "undofail: old=\(addrNames(old)) new=\(addrNames(new)); "
            }
        }
        check("direct carryOver undoes .json (and restores stray receipt) on .sqlite move failure, keeping .carry if undo fails", ok, detail)

        // activate refuses the switch and rolls back all carried pairs (CA + DE-BE) to target
        var actOK = true, actDetail = ""
        let (target, staged, settings) = try makeUpgradeFixture("activate-partial")
        for spec in pairSpecs {
            try writeSized(target.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), prefix: origPrefix, size: spec.size)
            try write(target.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), spec.receiptJSON)
        }
        PackInstall.testCarryMove = { from, to in
            if from.lastPathComponent == "DE-BE.sqlite" { throw CocoaError(.fileWriteNoPermission) }
            try ZipInstall.move(from, to)
        }
        defer { PackInstall.testCarryMove = nil }
        var threwActivate = false
        do {
            _ = try PackInstall.activate(staged, settings: settings)
        } catch InstallError.activate {
            threwActivate = true
        } catch {
            actOK = false; actDetail += "wrong error: \(error); "
        }
        let targetF = addrNames(target), newF = addrNames(staged.newLib)
        if !threwActivate || targetF != ["CA.json", "CA.sqlite", "DE-BE.json", "DE-BE.sqlite"] || !newF.isEmpty
            || !isCertified(target, pairSpecs[0]) || !isCertified(target, pairSpecs[1]) {
            actOK = false; actDetail += "threw=\(threwActivate) target=\(targetF) new=\(newF); "
        }
        check("PackInstall.activate refuses switch on partial carry failure and retains intact pairs in target", actOK, actDetail)
    }

    // 5. .carry record write failure -> neither file moves
    do {
        var ok = true, detail = ""
        for spec in pairSpecs {
            let old = try library("recfail-\(spec.id)-old", pack: "small", map: "base")
            let new = try library("recfail-\(spec.id)-new", pack: "medium", map: "CA")
            try writeSized(old.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), prefix: origPrefix, size: spec.size)
            try write(old.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), spec.receiptJSON)
            var called = false
            PackInstall.testCarryRecordWrite = { _, _ in
                called = true
                throw CocoaError(.fileWriteOutOfSpace)
            }
            defer { PackInstall.testCarryRecordWrite = nil }
            PackInstall.carryOver(old, new)
            if !called || addrNames(old) != ["\(spec.id).json", "\(spec.id).sqlite"] || !addrNames(new).isEmpty {
                ok = false; detail += "direct-\(spec.id): called=\(called) old=\(addrNames(old)) new=\(addrNames(new)); "
            }
        }
        let (target, staged, settings) = try makeUpgradeFixture("recfail-activate")
        try writeSized(target.appendingPathComponent("derived/geo/addresses/DE-BE.sqlite"), prefix: origPrefix, size: pairSpecs[1].size)
        try write(target.appendingPathComponent("derived/geo/addresses/DE-BE.json"), pairSpecs[1].receiptJSON)
        PackInstall.testCarryRecordWrite = { _, _ in throw CocoaError(.fileWriteOutOfSpace) }
        defer { PackInstall.testCarryRecordWrite = nil }
        var refused = false
        do { _ = try PackInstall.activate(staged, settings: settings) } catch InstallError.activate { refused = true } catch {}
        if !refused || addrNames(target) != ["DE-BE.json", "DE-BE.sqlite"] || !addrNames(staged.newLib).isEmpty {
            ok = false; detail += "activate: refused=\(refused) target=\(addrNames(target)) new=\(addrNames(staged.newLib)); "
        }
        check("carryOver and activate abort without moving either half when writing .carry fails (CA and DE-BE)", ok, detail)
    }

    // 6. Interrupted carry (stop after .json moved with .carry written): resume forward, resume back, and activate rollback
    do {
        var ok = true, detail = ""
        for spec in pairSpecs {
            // 6a: resume forward
            do {
                let old = try library("intr-fwd-\(spec.id)-old", pack: "small", map: "base")
                let new = try library("intr-fwd-\(spec.id)-new", pack: "medium", map: "CA")
                try writeSized(old.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), prefix: origPrefix, size: spec.size)
                try write(old.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), spec.receiptJSON)
                PackInstall.testCarryMove = { from, to in
                    if from.lastPathComponent.hasSuffix(".sqlite") { throw PackInstall.SimulatedCrash() }
                    try ZipInstall.move(from, to)
                }
                PackInstall.carryOver(old, new)
                PackInstall.testCarryMove = nil
                if addrNames(old) != ["\(spec.id).sqlite"] || addrNames(new) != ["\(spec.id).carry", "\(spec.id).json"] {
                    ok = false; detail += "fwd-stop-\(spec.id): old=\(addrNames(old)) new=\(addrNames(new)); "
                }
                PackInstall.carryOver(old, new)
                if !addrNames(old).isEmpty || addrNames(new) != ["\(spec.id).json", "\(spec.id).sqlite"] || !isCertified(new, spec) {
                    ok = false; detail += "fwd-resume-\(spec.id): old=\(addrNames(old)) new=\(addrNames(new)) cert=\(isCertified(new, spec)); "
                }
            }
            // 6b: resume backward
            do {
                let old = try library("intr-back-\(spec.id)-old", pack: "small", map: "base")
                let new = try library("intr-back-\(spec.id)-new", pack: "medium", map: "CA")
                try writeSized(old.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), prefix: origPrefix, size: spec.size)
                try write(old.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), spec.receiptJSON)
                PackInstall.testCarryMove = { from, to in
                    if from.lastPathComponent.hasSuffix(".sqlite") { throw PackInstall.SimulatedCrash() }
                    try ZipInstall.move(from, to)
                }
                PackInstall.carryOver(old, new)
                PackInstall.testCarryMove = nil
                PackInstall.carryOver(new, old)
                if addrNames(old) != ["\(spec.id).json", "\(spec.id).sqlite"] || !addrNames(new).isEmpty || !isCertified(old, spec) {
                    ok = false; detail += "back-resume-\(spec.id): old=\(addrNames(old)) new=\(addrNames(new)); "
                }
            }
            // 6c: resumed via activate, then switch refused -> BOTH halves go back together
            do {
                let (target, staged, settings) = try makeUpgradeFixture("intr-refuse-\(spec.id)")
                try writeSized(target.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), prefix: origPrefix, size: spec.size)
                try write(target.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), spec.receiptJSON)
                PackInstall.testCarryMove = { from, to in
                    if from.lastPathComponent.hasSuffix(".sqlite") { throw PackInstall.SimulatedCrash() }
                    try ZipInstall.move(from, to)
                }
                PackInstall.carryOver(target, staged.newLib)
                PackInstall.testCarryMove = nil
                PackInstall.testFailMoveAside = true
                defer { PackInstall.testFailMoveAside = false }
                var refused = false
                do { _ = try PackInstall.activate(staged, settings: settings) } catch InstallError.activate { refused = true } catch {}
                if !refused || addrNames(target) != ["\(spec.id).json", "\(spec.id).sqlite"] || !addrNames(staged.newLib).isEmpty || !isCertified(target, spec) {
                    ok = false; detail += "refuse-\(spec.id): refused=\(refused) target=\(addrNames(target)) new=\(addrNames(staged.newLib)); "
                }
            }
        }
        check("interrupted carry resumes forward/backward and rolls back both halves when activate is refused (CA and DE-BE)", ok, detail)
    }

    // Helper for Cases 7 & 9: stopped carry followed by optional index replacement, then forward activate or backward carryOver
    func runStoppedCarry(_ spec: PairSpec, how: String, back: Bool, sameCtimeAsMtime: Bool) throws -> (ok: Bool, detail: String) {
        let tag = "sc-\(spec.id)-\(how)-\(back)-\(sameCtimeAsMtime)"
        let (target, staged, settings) = try makeUpgradeFixture(tag)
        let indexURL = target.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite")
        let receiptURL = target.appendingPathComponent("derived/geo/addresses/\(spec.id).json")
        try writeSized(indexURL, prefix: origPrefix, size: spec.size)
        try write(receiptURL, spec.receiptJSON)

        if sameCtimeAsMtime {
            PackInstall.testStat = { url in
                PackInstall.realFileStat(url).map { PackInstall.CarryFileStat(size: $0.size, mtimeNs: $0.mtimeNs, ctimeNs: $0.mtimeNs, ino: $0.ino) }
            }
        }
        defer { PackInstall.testStat = nil; PackInstall.testCarryMove = nil }

        PackInstall.testCarryMove = { from, to in
            if from.lastPathComponent.hasSuffix(".sqlite") { throw PackInstall.SimulatedCrash() }
            try ZipInstall.move(from, to)
        }
        PackInstall.carryOver(target, staged.newLib)
        PackInstall.testCarryMove = nil

        var wantPrefix = origPrefix
        if how != "left alone" {
            wantPrefix = otherPrefix
            guard let was = PackInstall.realFileStat(indexURL) else { return (false, "\(tag): missing stat") }
            usleep(50_000)
            switch how {
            case "renamed over":
                let other = indexURL.deletingLastPathComponent().appendingPathComponent("other.tmp")
                try writeSized(other, prefix: otherPrefix, size: spec.size, backdated: false)
                try setMtimeNs(other, was.mtimeNs)
                try ZipInstall.move(other, indexURL)
            case "deleted first":
                try fm.removeItem(at: indexURL)
                try writeSized(indexURL, prefix: otherPrefix, size: spec.size, backdated: false)
                try setMtimeNs(indexURL, was.mtimeNs)
            case "written to":
                try overwriteInPlace(indexURL, prefix: otherPrefix, keepMtimeNs: was.mtimeNs)
            default:
                return (false, "unknown how \(how)")
            }
            guard let now = PackInstall.realFileStat(indexURL), now.size == was.size, now.mtimeNs == was.mtimeNs else {
                return (false, "\(tag): size/mtime not preserved")
            }
        }

        let libs: [URL]
        if back {
            PackInstall.carryOver(staged.newLib, target)
            libs = [target, staged.newLib]
        } else {
            let outcome = try PackInstall.activate(staged, settings: settings)
            guard case .switched(let oldLib) = outcome, let oldLib else { return (false, "\(tag): switch failed \(outcome)") }
            libs = [target, oldLib]
        }

        let wantCertified = !sameCtimeAsMtime && how == "left alone"
        let gotCertified = isCertified(target, spec)
        let sqlitePrefixes = libs.compactMap { readPrefix($0.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), count: wantPrefix.count) }
        let receipts = libs.compactMap { ZipInstall.readJSON($0.appendingPathComponent("derived/geo/addresses/\(spec.id).json"))?["files"] as? [String: String] }
        let carryLeftovers = libs.flatMap { addrNames($0) }.filter { $0.hasSuffix(".carry") }
        let passed = (gotCertified == wantCertified) && sqlitePrefixes == [wantPrefix] && receipts == [spec.receiptFiles] && carryLeftovers.isEmpty
        return (passed, passed ? "" : "\(tag): cert=\(gotCertified)/\(wantCertified) pfx=\(sqlitePrefixes) rec=\(receipts.count) carry=\(carryLeftovers)")
    }

    // 7. Replaced index after interrupted carry (renamed over, deleted first, written to in-place) -> never joined / never certified
    do {
        var ok = true, detail = ""
        for spec in pairSpecs {
            for how in ["left alone", "renamed over", "deleted first", "written to"] {
                for back in [false, true] {
                    let r = try runStoppedCarry(spec, how: how, back: back, sameCtimeAsMtime: false)
                    if !r.ok { ok = false; detail += r.detail + "; " }
                }
            }
        }
        check("replaced index after interrupted carry (rename, delete+recreate, in-place write) is never joined or certified (CA and DE-BE)", ok, detail)
    }

    // 8. Replaced receipt after interrupted carry (same size + same mtime) -> not joined
    do {
        var ok = true, detail = ""
        for spec in pairSpecs {
            for back in [false, true] {
                let tag = "rep-rec-\(spec.id)-\(back)"
                let old = try library("\(tag)-old", pack: "small", map: "base")
                let new = try library("\(tag)-new", pack: "medium", map: "CA")
                try writeSized(old.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), prefix: origPrefix, size: spec.size)
                try write(old.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), spec.receiptJSON)
                PackInstall.testCarryMove = { from, to in
                    if from.lastPathComponent.hasSuffix(".sqlite") { throw PackInstall.SimulatedCrash() }
                    try ZipInstall.move(from, to)
                }
                PackInstall.carryOver(old, new)
                PackInstall.testCarryMove = nil
                let movedRec = new.appendingPathComponent("derived/geo/addresses/\(spec.id).json")
                let was = PackInstall.realFileStat(movedRec)!
                try overwriteInPlace(movedRec, prefix: spec.altReceiptJSON, keepMtimeNs: was.mtimeNs)
                let now = PackInstall.realFileStat(movedRec)!
                if now.size != was.size || now.mtimeNs != was.mtimeNs {
                    ok = false; detail += "\(tag): receipt size/mtime differed; "
                }
                if back { PackInstall.carryOver(new, old) } else { PackInstall.carryOver(old, new) }
                if addrNames(old) != ["\(spec.id).sqlite"] || addrNames(new) != ["\(spec.id).json"]
                    || isCertified(old, spec) || isCertified(new, spec) {
                    ok = false; detail += "\(tag): old=\(addrNames(old)) new=\(addrNames(new)); "
                }
            }
        }
        check("replaced receipt (same size and mtime) after interrupted carry is never joined (CA and DE-BE)", ok, detail)
    }

    // 9. No distinct change time (ctimeNs == mtimeNs, emulating FAT/exFAT): normal pair moves & rolls back; stopped carry fails closed
    do {
        var ok = true, detail = ""
        PackInstall.testStat = { url in
            PackInstall.realFileStat(url).map { PackInstall.CarryFileStat(size: $0.size, mtimeNs: $0.mtimeNs, ctimeNs: $0.mtimeNs, ino: $0.ino) }
        }
        defer { PackInstall.testStat = nil; PackInstall.testFailMoveAside = false }

        for spec in pairSpecs {
            let (target, staged, settings) = try makeUpgradeFixture("noctime-normal-\(spec.id)")
            try writeSized(target.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), prefix: origPrefix, size: spec.size)
            try write(target.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), spec.receiptJSON)
            // First: refused switch rolls back cleanly
            PackInstall.testFailMoveAside = true
            var refused = false
            do { _ = try PackInstall.activate(staged, settings: settings) } catch InstallError.activate { refused = true } catch {}
            PackInstall.testFailMoveAside = false
            if !refused || addrNames(target) != ["\(spec.id).json", "\(spec.id).sqlite"] || !addrNames(staged.newLib).isEmpty {
                ok = false; detail += "rollback-\(spec.id): refused=\(refused) target=\(addrNames(target)) new=\(addrNames(staged.newLib)); "
            }
            // Second: ordinary switch moves whole pair cleanly without leaving .carry
            let out = try PackInstall.activate(staged, settings: settings)
            guard case .switched(let oldLib) = out, let oldLib else {
                ok = false; detail += "switch-\(spec.id): \(out); "; continue
            }
            if addrNames(target) != ["\(spec.id).json", "\(spec.id).sqlite"] || !addrNames(oldLib).isEmpty || !isCertified(target, spec) {
                ok = false; detail += "after-\(spec.id): target=\(addrNames(target)) old=\(addrNames(oldLib)); "
            }
        }
        PackInstall.testStat = nil

        for spec in pairSpecs {
            for how in ["left alone", "renamed over", "written to"] {
                for back in [false, true] {
                    let r = try runStoppedCarry(spec, how: how, back: back, sameCtimeAsMtime: true)
                    if !r.ok { ok = false; detail += r.detail + "; " }
                }
            }
        }
        check("without distinct change time (ctime == mtime): whole pair moves/rolls back, stopped carry fails closed (CA and DE-BE)", ok, detail)
    }

    // 10. End-to-end recovery before target rename -> recoverIfNeeded -> next PackInstall.stage (#754 review)
    func makeFakePackZip(_ name: String, pack: String, map: String, marker: String) throws -> URL {
        let src = here.appendingPathComponent("rec-zip-\(name)-src")
        try? fm.removeItem(at: src)
        let lib = src.appendingPathComponent("LastbookData")
        try write(lib.appendingPathComponent("pack.json"), "{\"name\": \"\(pack)\", \"size\": \"\(pack)\", \"map\": \"\(map)\"}")
        try write(lib.appendingPathComponent("library-data/catalog.json"), "[]")
        try write(lib.appendingPathComponent("derived/geo/map.sqlite"), "map of \(map)")
        try write(lib.appendingPathComponent("\(marker).txt"), marker)
        let zip = here.appendingPathComponent("Lastbook-Pack-\(name).zip")
        try? fm.removeItem(at: zip)
        let pr = Process(); pr.executableURL = URL(fileURLWithPath: "/usr/bin/zip"); pr.currentDirectoryURL = src
        pr.arguments = ["-qr", zip.path, "LastbookData"]; try pr.run(); pr.waitUntilExit()
        guard pr.terminationStatus == 0 else { throw InstallError.damaged("zip failed for \(name)") }
        return zip
    }
    func writePendingRecord(settings: URL, target: URL, newLib: URL, switched: Bool = false) throws -> URL {
        let pending = PackInstall.pendingFile(settings)
        let rec: [String: Any] = [
            "kind": "pack", "new": newLib.path, "target": target.path,
            "old": PackInstall.oldName(target).path, "switched": switched,
            "written": Date().timeIntervalSince1970,
        ]
        try ZipInstall.writeJSON(pending, rec)
        return pending
    }
    func pairsIntact(in root: URL) -> Bool {
        guard addrNames(root) == ["CA.json", "CA.sqlite", "DE-BE.json", "DE-BE.sqlite"] else { return false }
        return pairSpecs.allSatisfy { spec in
            readPrefix(root.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), count: origPrefix.count) == origPrefix
                && isCertified(root, spec)
        }
    }

    let zip1 = try makeFakePackZip("rec-v1", pack: "medium", map: "CA", marker: "stage-one")
    let zip2 = try makeFakePackZip("rec-v2", pack: "medium", map: "CA", marker: "stage-two")

    // 10a: Interrupted after full carryOverChecked before target rename -> recoverIfNeeded -> next PackInstall.stage
    do {
        let target = try library("rec-full", pack: "small", map: "base")
        let settings = here.appendingPathComponent("rec-full-settings")
        try fm.createDirectory(at: settings, withIntermediateDirectories: true)
        for spec in pairSpecs {
            try writeSized(target.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), prefix: origPrefix, size: spec.size)
            try write(target.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), spec.receiptJSON)
        }
        let s1 = try PackInstall.stage(zip: zip1, target: target, entry: nil, includeVideoCopies: true, settings: settings)
        let pending = try writePendingRecord(settings: settings, target: target, newLib: s1.newLib)
        var moved: [String] = []
        try PackInstall.carryOverChecked(target, s1.newLib, moved: &moved)
        let carriedBeforeCrash = addrNames(target).isEmpty && addrNames(s1.newLib) == ["CA.json", "CA.sqlite", "DE-BE.json", "DE-BE.sqlite"]
        let out = PackInstall.recoverIfNeeded(target: target, settings: settings)
        var restoredOK = false
        if case .restored? = out { restoredOK = true }
        let afterRecover = restoredOK && !fm.fileExists(atPath: pending.path) && pairsIntact(in: target) && addrNames(s1.newLib).isEmpty
        let s2 = try PackInstall.stage(zip: zip2, target: target, entry: nil, includeVideoCopies: true, settings: settings)
        let afterNextStage = s2.pack == "medium" && pairsIntact(in: target)
        check("recoverIfNeeded restores full carryOver before target rename so next PackInstall.stage keeps CA and DE-BE intact",
              carriedBeforeCrash && afterRecover && afterNextStage,
              "pre=\(carriedBeforeCrash) recover=\(afterRecover) nextStage=\(afterNextStage) target=\(addrNames(target))")
    }

    // 10b: Interrupted mid-carry (CA complete in newLib, DE-BE.json + DE-BE.carry in newLib, DE-BE.sqlite still in target) -> recoverIfNeeded -> next PackInstall.stage
    do {
        let target = try library("rec-partial", pack: "small", map: "base")
        let settings = here.appendingPathComponent("rec-partial-settings")
        try fm.createDirectory(at: settings, withIntermediateDirectories: true)
        for spec in pairSpecs {
            try writeSized(target.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), prefix: origPrefix, size: spec.size)
            try write(target.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), spec.receiptJSON)
        }
        let s1 = try PackInstall.stage(zip: zip1, target: target, entry: nil, includeVideoCopies: true, settings: settings)
        let pending = try writePendingRecord(settings: settings, target: target, newLib: s1.newLib)
        PackInstall.testCarryMove = { from, to in
            if from.lastPathComponent == "DE-BE.sqlite" { throw PackInstall.SimulatedCrash() }
            try ZipInstall.move(from, to)
        }
        defer { PackInstall.testCarryMove = nil }
        var moved: [String] = []
        do { try PackInstall.carryOverChecked(target, s1.newLib, moved: &moved) } catch is PackInstall.SimulatedCrash {}
        PackInstall.testCarryMove = nil
        let splitStateOK = addrNames(target) == ["DE-BE.sqlite"]
            && addrNames(s1.newLib) == ["CA.json", "CA.sqlite", "DE-BE.carry", "DE-BE.json"]
        let out = PackInstall.recoverIfNeeded(target: target, settings: settings)
        var restoredOK = false
        if case .restored? = out { restoredOK = true }
        let afterRecover = restoredOK && !fm.fileExists(atPath: pending.path) && pairsIntact(in: target) && addrNames(s1.newLib).isEmpty
        let s2 = try PackInstall.stage(zip: zip2, target: target, entry: nil, includeVideoCopies: true, settings: settings)
        let afterNextStage = s2.pack == "medium" && pairsIntact(in: target)
        check("recoverIfNeeded restores mid-carry partial pair before target rename so next PackInstall.stage keeps CA and DE-BE intact",
              splitStateOK && afterRecover && afterNextStage,
              "split=\(splitStateOK) recover=\(afterRecover) nextStage=\(afterNextStage) target=\(addrNames(target)) new=\(addrNames(s1.newLib))")
    }

    // 10c: Failed return during recoverIfNeeded -> pending preserved -> PackInstall.stage refuses to wipe unpack/ -> retry succeeds
    do {
        let target = try library("rec-failguard", pack: "small", map: "base")
        let settings = here.appendingPathComponent("rec-failguard-settings")
        try fm.createDirectory(at: settings, withIntermediateDirectories: true)
        for spec in pairSpecs {
            try writeSized(target.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), prefix: origPrefix, size: spec.size)
            try write(target.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), spec.receiptJSON)
        }
        let s1 = try PackInstall.stage(zip: zip1, target: target, entry: nil, includeVideoCopies: true, settings: settings)
        let pending = try writePendingRecord(settings: settings, target: target, newLib: s1.newLib)
        var moved: [String] = []
        try PackInstall.carryOverChecked(target, s1.newLib, moved: &moved)

        PackInstall.testCarryMove = { from, to in
            if from.lastPathComponent == "DE-BE.sqlite" { throw CocoaError(.fileWriteNoPermission) }
            try ZipInstall.move(from, to)
        }
        defer { PackInstall.testCarryMove = nil }
        let failOut = PackInstall.recoverIfNeeded(target: target, settings: settings)
        PackInstall.testCarryMove = nil

        var failRestored = false
        if case .restored? = failOut { failRestored = true }
        let failedCleanly = failRestored && fm.fileExists(atPath: pending.path)
            && addrNames(s1.newLib) == ["DE-BE.json", "DE-BE.sqlite"]
            && addrNames(target) == ["CA.json", "CA.sqlite"]

        var stageBlocked = false
        do {
            _ = try PackInstall.stage(zip: zip2, target: target, entry: nil, includeVideoCopies: true, settings: settings)
        } catch InstallError.activate {
            stageBlocked = true
        }
        let preservedInUnpack = stageBlocked && fm.fileExists(atPath: pending.path)
            && addrNames(s1.newLib) == ["DE-BE.json", "DE-BE.sqlite"]

        let retryOut = PackInstall.recoverIfNeeded(target: target, settings: settings)
        var retryRestored = false
        if case .restored? = retryOut { retryRestored = true }
        let retryOK = retryRestored && !fm.fileExists(atPath: pending.path) && pairsIntact(in: target) && addrNames(s1.newLib).isEmpty

        let s2 = try PackInstall.stage(zip: zip2, target: target, entry: nil, includeVideoCopies: true, settings: settings)
        let finalStageOK = s2.pack == "medium" && pairsIntact(in: target)

        check("failed recoverIfNeeded keeps pending, stage refuses to wipe unpack/, and retry recovers DE-BE cleanly",
              failedCleanly && preservedInUnpack && retryOK && finalStageOK,
              "fail=\(failedCleanly) blocked=\(preservedInUnpack) retry=\(retryOK) stage=\(finalStageOK) target=\(addrNames(target)) new=\(addrNames(s1.newLib))")
    }

    // 11a: Exact #754 scenario — failed recoverIfNeeded (full carry AND partial carry) -> normal launch Installer.afterOpen
    //      & PackInstall.cleanupAfterOpen -> stage & Installer.install refuse -> retry recovers -> afterOpen -> next stage
    do {
        var ok = true, detail = ""
        for partial in [false, true] {
            let tag = partial ? "afteropen-partial" : "afteropen-full"
            let target = try library(tag, pack: "small", map: "base")
            let settings = here.appendingPathComponent("\(tag)-settings")
            try fm.createDirectory(at: settings, withIntermediateDirectories: true)
            for spec in pairSpecs {
                try writeSized(target.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), prefix: origPrefix, size: spec.size)
                try write(target.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), spec.receiptJSON)
            }
            let s1 = try PackInstall.stage(zip: zip1, target: target, entry: nil, includeVideoCopies: true, settings: settings)
            let pending = try writePendingRecord(settings: settings, target: target, newLib: s1.newLib)

            if partial {
                PackInstall.testCarryMove = { from, to in
                    if from.lastPathComponent == "DE-BE.sqlite" { throw PackInstall.SimulatedCrash() }
                    try ZipInstall.move(from, to)
                }
                var moved: [String] = []
                do { try PackInstall.carryOverChecked(target, s1.newLib, moved: &moved) } catch is PackInstall.SimulatedCrash {}
                PackInstall.testCarryMove = nil
                // Fail returning DE-BE.json during recoverIfNeeded
                PackInstall.testCarryMove = { from, to in
                    if from.lastPathComponent == "DE-BE.json" { throw CocoaError(.fileWriteNoPermission) }
                    try ZipInstall.move(from, to)
                }
            } else {
                var moved: [String] = []
                try PackInstall.carryOverChecked(target, s1.newLib, moved: &moved)
                PackInstall.testCarryMove = { from, to in
                    if from.lastPathComponent == "DE-BE.sqlite" { throw CocoaError(.fileWriteNoPermission) }
                    try ZipInstall.move(from, to)
                }
            }
            defer { PackInstall.testCarryMove = nil; Installer.packTargetOverride = nil }

            let failOut = PackInstall.recoverIfNeeded(target: target, settings: settings)
            PackInstall.testCarryMove = nil
            var failRestored = false
            if case .restored? = failOut { failRestored = true }

            // Normal app launch opens the old library and runs Installer.afterOpen + PackInstall.cleanupAfterOpen.
            Library.shared.useForTesting(target)
            Installer.packTargetOverride = target
            Installer.afterOpen(settings: settings)
            PackInstall.cleanupAfterOpen(target: target, settings: settings)

            let expectedInUnpack = partial ? ["DE-BE.carry", "DE-BE.json"] : ["DE-BE.json", "DE-BE.sqlite"]
            let survivedCleanup = failRestored
                && fm.fileExists(atPath: pending.path)
                && addrNames(s1.newLib) == expectedInUnpack
                && ((try? String(contentsOf: s1.newLib.appendingPathComponent("derived/geo/addresses/DE-BE.json"), encoding: .utf8)) == pairSpecs[1].receiptJSON)
                && (partial
                    ? readPrefix(target.appendingPathComponent("derived/geo/addresses/DE-BE.sqlite"), count: origPrefix.count) == origPrefix
                    : readPrefix(s1.newLib.appendingPathComponent("derived/geo/addresses/DE-BE.sqlite"), count: origPrefix.count) == origPrefix)

            var stageRefused = false
            do { _ = try PackInstall.stage(zip: zip2, target: target, entry: nil, includeVideoCopies: true, settings: settings) }
            catch InstallError.activate { stageRefused = true }
            var installerRefused = false
            do { _ = try Installer.install(file: zip2, state: nil, allowUnlisted: true, settings: settings) }
            catch InstallError.activate { installerRefused = true }
            let refusedAndIntact = stageRefused && installerRefused && fm.fileExists(atPath: pending.path) && addrNames(s1.newLib) == expectedInUnpack

            let retryOut = PackInstall.recoverIfNeeded(target: target, settings: settings)
            var retryRestored = false
            if case .restored? = retryOut { retryRestored = true }
            Installer.afterOpen(settings: settings)
            let s2 = try PackInstall.stage(zip: zip2, target: target, entry: nil, includeVideoCopies: true, settings: settings)
            let retryAndStageOK = retryRestored && !fm.fileExists(atPath: pending.path) && s2.pack == "medium" && pairsIntact(in: target)

            if !(survivedCleanup && refusedAndIntact && retryAndStageOK) {
                ok = false
                detail += "\(tag): cleanup=\(survivedCleanup) refused=\(refusedAndIntact) retry=\(retryAndStageOK) unpack=\(addrNames(s1.newLib)) target=\(addrNames(target)); "
            }
        }
        check("after failed recovery, Installer.afterOpen and cleanupAfterOpen preserve pending/unpack, stage & Installer.install refuse, and retry recovers cleanly", ok, detail)
    }

    // 11b: Normal completed switch (switched == true) allows sequential stage before cleanupAfterOpen, and cleanupAfterOpen removes pending + unpack
    do {
        let target = try library("completed-cleanup", pack: "small", map: "base")
        let settings = here.appendingPathComponent("completed-cleanup-settings")
        try fm.createDirectory(at: settings, withIntermediateDirectories: true)
        for spec in pairSpecs {
            try writeSized(target.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), prefix: origPrefix, size: spec.size)
            try write(target.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), spec.receiptJSON)
        }
        let s1 = try PackInstall.stage(zip: zip1, target: target, entry: nil, includeVideoCopies: true, settings: settings)
        let out = try PackInstall.activate(s1, settings: settings)
        var switchedOK = false
        if case .switched = out { switchedOK = true }
        let pending = PackInstall.pendingFile(settings)
        // Sequential stage before cleanupAfterOpen succeeds when switched == true && isLibrary(target)
        let s2 = try PackInstall.stage(zip: zip2, target: target, entry: nil, includeVideoCopies: true, settings: settings)
        let unpackDir = ZipInstall.workFolder(target).appendingPathComponent("unpack")
        let stagedBeforeCleanup = s2.pack == "medium" && fm.fileExists(atPath: pending.path) && fm.fileExists(atPath: unpackDir.path)
        PackInstall.cleanupAfterOpen(target: target, settings: settings)
        let cleanedOK = !fm.fileExists(atPath: pending.path) && !fm.fileExists(atPath: unpackDir.path) && pairsIntact(in: target)
        check("completed switch (switched == true) permits sequential stage and cleanupAfterOpen removes pending and unpack while keeping CA and DE-BE",
              switchedOK && stagedBeforeCleanup && cleanedOK,
              "switched=\(switchedOK) seqStage=\(stagedBeforeCleanup) cleaned=\(cleanedOK)")
    }

    // 11c: Broken new library (verifyOrRestore -> .failed) with failed return from .failed -> pending rewritten to switched=false,
    //      cleanupAfterOpen preserves pending, deleteOld & stage refuse, retry recovers DE-BE from .failed, then deleteOld & stage succeed
    do {
        let base = here.appendingPathComponent("failed-recovery")
        try? fm.removeItem(at: base)
        let target = base.appendingPathComponent("LastbookData")
        let old = base.appendingPathComponent("LastbookData.old-20261230")
        let failed = base.appendingPathComponent("LastbookData.failed")
        let settings = base.appendingPathComponent("settings")
        try fm.createDirectory(at: settings, withIntermediateDirectories: true)
        // Old valid library aside
        try write(old.appendingPathComponent("pack.json"), "{\"name\": \"small\", \"size\": \"small\", \"map\": \"base\"}")
        try write(old.appendingPathComponent("library-data/catalog.json"), "[]")
        try write(old.appendingPathComponent("derived/geo/map.sqlite"), "map of base")
        // Broken new library at target (missing catalog.json) holding carried CA and DE-BE
        try write(target.appendingPathComponent("pack.json"), "{\"name\": \"medium\", \"size\": \"medium\", \"map\": \"CA\"}")
        for spec in pairSpecs {
            try writeSized(target.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), prefix: origPrefix, size: spec.size)
            try write(target.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), spec.receiptJSON)
        }
        let unpackLib = ZipInstall.workFolder(target).appendingPathComponent("unpack/LastbookData")
        let pending = PackInstall.pendingFile(settings)
        try ZipInstall.writeJSON(pending, [
            "kind": "pack", "new": unpackLib.path, "target": target.path,
            "old": old.path, "switched": true, "written": Date().timeIntervalSince1970,
        ])

        PackInstall.testCarryMove = { from, to in
            if from.lastPathComponent == "DE-BE.sqlite" { throw CocoaError(.fileWriteNoPermission) }
            try ZipInstall.move(from, to)
        }
        defer { PackInstall.testCarryMove = nil }
        let out1 = PackInstall.recoverIfNeeded(target: target, settings: settings)
        PackInstall.testCarryMove = nil
        var restored1 = false
        if case .restored? = out1 { restored1 = true }
        let rewritten = ZipInstall.readJSON(pending)
        let rewrittenOK = restored1
            && (rewritten?["switched"] as? Bool) == false
            && (rewritten?["new"] as? String).map(ZipInstall.realPath) == ZipInstall.realPath(failed.path)
            && addrNames(failed) == ["DE-BE.json", "DE-BE.sqlite"]
            && addrNames(target) == ["CA.json", "CA.sqlite"]

        PackInstall.cleanupAfterOpen(target: target, settings: settings)
        let afterCleanupOK = fm.fileExists(atPath: pending.path) && addrNames(failed) == ["DE-BE.json", "DE-BE.sqlite"]

        var deleteRefused = false
        do { try PackInstall.deleteOld(failed, target: target, settings: settings) }
        catch InstallError.refused(let m) where m.contains("still needed to finish recovering") { deleteRefused = true }
        var stageRefused = false
        do { _ = try PackInstall.stage(zip: zip2, target: target, entry: nil, includeVideoCopies: true, settings: settings) }
        catch InstallError.activate { stageRefused = true }

        let out2 = PackInstall.recoverIfNeeded(target: target, settings: settings)
        var restored2 = false
        if case .restored? = out2 { restored2 = true }
        let recoveredOK = restored2 && !fm.fileExists(atPath: pending.path) && pairsIntact(in: target) && addrNames(failed).isEmpty

        try PackInstall.deleteOld(failed, target: target, settings: settings)
        let s2 = try PackInstall.stage(zip: zip2, target: target, entry: nil, includeVideoCopies: true, settings: settings)
        let postOK = !fm.fileExists(atPath: failed.path) && s2.pack == "medium" && pairsIntact(in: target)

        check("broken new library (.failed) failed return rewrites pending, blocks cleanup/deleteOld/stage, and recovers on retry",
              rewrittenOK && afterCleanupOK && deleteRefused && stageRefused && recoveredOK && postOK,
              "rewritten=\(rewrittenOK) cleanup=\(afterCleanupOK) delRef=\(deleteRefused) stgRef=\(stageRefused) rec=\(recoveredOK) post=\(postOK)")
    }

    // 11d: Pending recovery with target missing protects old in deleteOld; corrupt pack-pending.json fails closed
    do {
        let base = here.appendingPathComponent("missing-target-guard")
        try? fm.removeItem(at: base)
        let target = base.appendingPathComponent("LastbookData")
        let old = base.appendingPathComponent("LastbookData.old-20261230")
        let settings = base.appendingPathComponent("settings")
        try fm.createDirectory(at: settings, withIntermediateDirectories: true)
        try write(old.appendingPathComponent("pack.json"), "{\"name\": \"small\", \"size\": \"small\", \"map\": \"base\"}")
        try write(old.appendingPathComponent("library-data/catalog.json"), "[]")
        let unpackLib = ZipInstall.workFolder(target).appendingPathComponent("unpack/LastbookData")
        let pending = PackInstall.pendingFile(settings)
        try ZipInstall.writeJSON(pending, [
            "kind": "pack", "new": unpackLib.path, "target": target.path,
            "old": old.path, "switched": false, "written": Date().timeIntervalSince1970,
        ])
        var oldRefused = false
        do { try PackInstall.deleteOld(old, target: target, settings: settings) }
        catch InstallError.refused(let m) where m.contains("still needed to finish recovering") { oldRefused = true }

        // Corrupt pack-pending.json fails closed across cleanupAfterOpen, stage, and deleteOld
        try write(unpackLib.appendingPathComponent("derived/geo/addresses/DE-BE.sqlite"), "stranded")
        try write(pending, "{corrupt json")
        PackInstall.cleanupAfterOpen(target: target, settings: settings)
        let corruptPreserved = fm.fileExists(atPath: pending.path) && fm.fileExists(atPath: unpackLib.appendingPathComponent("derived/geo/addresses/DE-BE.sqlite").path)
        var corruptStageRefused = false
        do { _ = try PackInstall.stage(zip: zip2, target: target, entry: nil, includeVideoCopies: true, settings: settings) }
        catch InstallError.activate(let m) where m.contains("Finish recovery") && m.contains("LastbookData.setup/unpack")
            && !m.contains("Application Support") && !m.contains("Restart Lastbook") {
            corruptStageRefused = true
        }
        var corruptDeleteRefused = false
        do { try PackInstall.deleteOld(old, target: target, settings: settings) }
        catch InstallError.refused(let m) where m.contains("still needed to finish recovering") { corruptDeleteRefused = true }

        check("deleteOld protects old when target is missing, and corrupt pack-pending.json fails closed across cleanup, stage, and deleteOld",
              oldRefused && corruptPreserved && corruptStageRefused && corruptDeleteRefused,
              "oldRef=\(oldRefused) preserved=\(corruptPreserved) stageRef=\(corruptStageRefused) delRef=\(corruptDeleteRefused)")
    }

    // 11e: Foreign pack-pending.json (for target A) is not deleted by cleanupAfterOpen(B) or recoverIfNeeded(B) and does not block stage(B)
    do {
        let targetA = try library("foreign-a", pack: "small", map: "base")
        let targetB = try library("foreign-b", pack: "small", map: "base")
        let settings = here.appendingPathComponent("foreign-settings")
        try fm.createDirectory(at: settings, withIntermediateDirectories: true)
        let unpackA = ZipInstall.workFolder(targetA).appendingPathComponent("unpack/LastbookData")
        try write(unpackA.appendingPathComponent("derived/geo/addresses/DE-BE.sqlite"), "targetA-index")
        let pending = try writePendingRecord(settings: settings, target: targetA, newLib: unpackA, switched: false)

        PackInstall.cleanupAfterOpen(target: targetB, settings: settings)
        let recB = PackInstall.recoverIfNeeded(target: targetB, settings: settings)
        let sB = try PackInstall.stage(zip: zip2, target: targetB, entry: nil, includeVideoCopies: true, settings: settings)
        let foreignUntouched = fm.fileExists(atPath: pending.path)
            && fm.fileExists(atPath: unpackA.appendingPathComponent("derived/geo/addresses/DE-BE.sqlite").path)
            && recB == nil && sB.pack == "medium"
        check("foreign pack-pending.json is untouched by cleanupAfterOpen/recoverIfNeeded for another target and does not block its stage",
              foreignUntouched, "pending=\(fm.fileExists(atPath: pending.path)) recB=\(String(describing: recB))")
    }

    // 11f: Corrupt pack-pending.json with valid library and NO stranded data (no work/unpack AND empty work/unpack) ->
    //      launch #1 quarantines record with note, launch #2 is quiet, and PackInstall.stage succeeds
    do {
        var ok = true, detail = ""
        for withEmptyUnpack in [false, true] {
            let tag = withEmptyUnpack ? "corrupt-empty-unpack" : "corrupt-no-work"
            let target = try library(tag, pack: "small", map: "base")
            let settings = here.appendingPathComponent("\(tag)-settings")
            try fm.createDirectory(at: settings, withIntermediateDirectories: true)
            for spec in pairSpecs {
                try writeSized(target.appendingPathComponent("derived/geo/addresses/\(spec.id).sqlite"), prefix: origPrefix, size: spec.size)
                try write(target.appendingPathComponent("derived/geo/addresses/\(spec.id).json"), spec.receiptJSON)
            }
            if withEmptyUnpack {
                try fm.createDirectory(at: ZipInstall.workFolder(target).appendingPathComponent("unpack/LastbookData/derived/geo/addresses"), withIntermediateDirectories: true)
            }
            let rawCorrupt = "{corrupt-pending-record-\(tag)"
            let pending = PackInstall.pendingFile(settings)
            try write(pending, rawCorrupt)

            Installer.packTargetOverride = target
            Library.shared.useForTesting(target)
            defer { Installer.packTargetOverride = nil }

            let notes1 = Installer.atLaunch(settings: settings)
            Installer.afterOpen(settings: settings)
            let quarantined = ((try? fm.contentsOfDirectory(atPath: settings.path)) ?? [])
                .filter { $0.hasPrefix("pack-pending.corrupt-") && $0.hasSuffix(".json") }
            let quarantinedBytes = quarantined.first.flatMap { try? String(contentsOf: settings.appendingPathComponent($0), encoding: .utf8) }
            let launch1OK = notes1.count == 1
                && notes1[0].contains("pack-pending.corrupt-")
                && !fm.fileExists(atPath: pending.path)
                && quarantined.count == 1
                && quarantinedBytes == rawCorrupt
                && pairsIntact(in: target)

            let notes2 = Installer.atLaunch(settings: settings)
            Installer.afterOpen(settings: settings)
            let s = try PackInstall.stage(zip: zip2, target: target, entry: nil, includeVideoCopies: true, settings: settings)
            let launch2AndStageOK = notes2.isEmpty && s.pack == "medium" && pairsIntact(in: target)

            if !(launch1OK && launch2AndStageOK) {
                ok = false
                detail += "\(tag): l1=\(launch1OK) l2=\(launch2AndStageOK) notes1=\(notes1) notes2=\(notes2) q=\(quarantined); "
            }
        }
        check("corrupt pack-pending.json with valid library and no stranded data is quarantined on launch, quiet on second launch, and unblocks stage", ok, detail)
    }

    // 11g: Corrupt pack-pending.json WITH stranded files in work/unpack -> repeated launches return actionable guidance
    //      naming pack-pending.json and unpack (never "Restart Lastbook"), preserve stranded files, refuse stage/deleteOld,
    //      and unblock stage once manually cleared
    do {
        let target = try library("corrupt-with-stranded", pack: "small", map: "base")
        let old = target.deletingLastPathComponent().appendingPathComponent("LastbookData.old-20261230")
        try write(old.appendingPathComponent("pack.json"), "{\"name\": \"small\", \"size\": \"small\", \"map\": \"base\"}")
        try write(old.appendingPathComponent("library-data/catalog.json"), "[]")
        let settings = here.appendingPathComponent("corrupt-with-stranded-settings")
        try fm.createDirectory(at: settings, withIntermediateDirectories: true)
        let stranded = ZipInstall.workFolder(target).appendingPathComponent("unpack/LastbookData/derived/geo/addresses/DE-BE.sqlite")
        try write(stranded, "stranded-berlin-bytes")
        let pending = PackInstall.pendingFile(settings)
        try write(pending, "{corrupt-stranded")

        Installer.packTargetOverride = target
        Library.shared.useForTesting(target)
        defer { Installer.packTargetOverride = nil }

        let notes1 = Installer.atLaunch(settings: settings)
        Installer.afterOpen(settings: settings)
        let notes2 = Installer.atLaunch(settings: settings)
        Installer.afterOpen(settings: settings)

        let notesOK = [notes1, notes2].allSatisfy { ns in
            ns.count == 1 && ns[0].contains("Finish recovery") && ns[0].contains("LastbookData.setup/unpack")
                && !ns[0].contains("Application Support") && !ns[0].contains("Restart Lastbook")
        }
        let filesPreserved = (try? String(contentsOf: pending, encoding: .utf8)) == "{corrupt-stranded"
            && (try? String(contentsOf: stranded, encoding: .utf8)) == "stranded-berlin-bytes"

        var stageGuidanceOK = false
        do { _ = try PackInstall.stage(zip: zip2, target: target, entry: nil, includeVideoCopies: true, settings: settings) }
        catch InstallError.activate(let m) where m.contains("Finish recovery") && m.contains("LastbookData.setup/unpack")
            && !m.contains("Application Support") && !m.contains("Restart Lastbook") {
            stageGuidanceOK = true
        }
        var deleteOldRefused = false
        do { try PackInstall.deleteOld(old, target: target, settings: settings) }
        catch InstallError.refused(let m) where m.contains("still needed to finish recovering") {
            deleteOldRefused = true
        }

        try fm.removeItem(at: pending)
        let s = try PackInstall.stage(zip: zip2, target: target, entry: nil, includeVideoCopies: true, settings: settings)
        let unblockedAfterManualClear = s.pack == "medium"

        check("corrupt pack-pending.json with stranded files returns actionable guidance across repeated launches, preserves files, and unblocks after manual removal",
              notesOK && filesPreserved && stageGuidanceOK && deleteOldRefused && unblockedAfterManualClear,
              "notes=\(notesOK) files=\(filesPreserved) stage=\(stageGuidanceOK) del=\(deleteOldRefused) clear=\(unblockedAfterManualClear) n1=\(notes1) n2=\(notes2)")
    }

    // 11h: First-install variant — missing target, corrupt pack-pending.json, no unpack / .failed / .old-* ->
    //      launch #1 quarantines record without saying "kept your library", launch #2 is quiet, and stage succeeds
    do {
        let base = here.appendingPathComponent("first-install-corrupt")
        try? fm.removeItem(at: base)
        let target = base.appendingPathComponent("LastbookData")
        let settings = base.appendingPathComponent("settings")
        try fm.createDirectory(at: settings, withIntermediateDirectories: true)
        let rawCorrupt = "{first-install-corrupt"
        let pending = PackInstall.pendingFile(settings)
        try write(pending, rawCorrupt)

        Installer.packTargetOverride = target
        defer { Installer.packTargetOverride = nil }

        let notes1 = Installer.atLaunch(settings: settings)
        Installer.afterOpen(settings: settings)
        let quarantined = ((try? fm.contentsOfDirectory(atPath: settings.path)) ?? [])
            .filter { $0.hasPrefix("pack-pending.corrupt-") && $0.hasSuffix(".json") }
        let quarantinedBytes = quarantined.first.flatMap { try? String(contentsOf: settings.appendingPathComponent($0), encoding: .utf8) }
        let status1 = Installer.status(settings: settings)
        let launch1OK = notes1.count == 1
            && notes1[0].contains("pack-pending.corrupt-")
            && !notes1[0].contains("kept your library")
            && !fm.fileExists(atPath: pending.path)
            && quarantined.count == 1
            && quarantinedBytes == rawCorrupt
            && status1.corruptPending == nil

        let notes2 = Installer.atLaunch(settings: settings)
        Installer.afterOpen(settings: settings)
        let s = try PackInstall.stage(zip: zip1, target: target, entry: nil, includeVideoCopies: true, settings: settings)
        let launch2AndStageOK = notes2.isEmpty && s.pack == "medium"

        check("first-install missing target with corrupt pack-pending.json and no recovery files quarantines on launch and unblocks stage",
              launch1OK && launch2AndStageOK,
              "l1=\(launch1OK) l2=\(launch2AndStageOK) notes1=\(notes1) notes2=\(notes2) q=\(quarantined)")
    }

    // 11i: Missing target WITH LastbookData.old-* + corrupt pack-pending.json -> stays fail-closed, names .old-*,
    //      protects .old-* in deleteOld, and resolveCorruptPending keeps .old-* intact while unblocking stage & deleteOld
    do {
        let base = here.appendingPathComponent("missing-target-with-old-corrupt")
        try? fm.removeItem(at: base)
        let target = base.appendingPathComponent("LastbookData")
        let old = base.appendingPathComponent("LastbookData.old-20261230")
        let settings = base.appendingPathComponent("settings")
        try fm.createDirectory(at: settings, withIntermediateDirectories: true)
        try write(old.appendingPathComponent("pack.json"), "{\"name\": \"small\", \"size\": \"small\", \"map\": \"base\"}")
        try write(old.appendingPathComponent("library-data/catalog.json"), "[]")
        try writeSized(old.appendingPathComponent("derived/geo/addresses/DE-BE.sqlite"), prefix: origPrefix, size: pairSpecs[1].size)
        try write(old.appendingPathComponent("derived/geo/addresses/DE-BE.json"), pairSpecs[1].receiptJSON)
        let rawCorrupt = "{missing-target-with-old"
        let pending = PackInstall.pendingFile(settings)
        try write(pending, rawCorrupt)

        Installer.packTargetOverride = target
        defer { Installer.packTargetOverride = nil }

        let notes1 = Installer.atLaunch(settings: settings)
        Installer.afterOpen(settings: settings)
        let notes2 = Installer.atLaunch(settings: settings)
        Installer.afterOpen(settings: settings)
        let notice = PackInstall.corruptPendingNotice(for: target, settings: settings) ?? ""
        let failClosedOK = [notes1, notes2].allSatisfy { ns in
            ns.count == 1 && ns[0].contains("LastbookData.old-20261230") && ns[0].contains("Finish recovery")
                && !ns[0].contains("Application Support") && !ns[0].contains("Restart Lastbook")
        }
            && notice.contains("LastbookData.old-20261230") && notice.contains("Finish recovery")
            && !notice.contains("Application Support") && !notice.contains("Restart Lastbook")
            && fm.fileExists(atPath: pending.path)

        var delRefused = false
        do { try PackInstall.deleteOld(old, target: target, settings: settings) }
        catch InstallError.refused(let m) where m.contains("still needed to finish recovering") { delRefused = true }
        var stageRefused = false
        do { _ = try PackInstall.stage(zip: zip1, target: target, entry: nil, includeVideoCopies: true, settings: settings) }
        catch InstallError.activate { stageRefused = true }

        let resolveMsgWithoutUnpack = try PackInstall.resolveCorruptPending(target: target, settings: settings)
        let quarantined = ((try? fm.contentsOfDirectory(atPath: settings.path)) ?? [])
            .filter { $0.hasPrefix("pack-pending.corrupt-") && $0.hasSuffix(".json") }
        let resolvedOK = MapInstall.isLibrary(old)
            && PackInstall.needsDeleteConfirmation(old, target: target)
            && isCertified(old, pairSpecs[1])
            && !fm.fileExists(atPath: pending.path)
            && quarantined.count == 1
            && Installer.status(settings: settings).corruptPending == nil
            && resolveMsgWithoutUnpack.contains("On My iPad › Lastbook")
            && resolveMsgWithoutUnpack.contains("Use a LastbookData folder")

        let s = try PackInstall.stage(zip: zip1, target: target, entry: nil, includeVideoCopies: true, settings: settings)
        try PackInstall.deleteOld(old, target: target, settings: settings)
        let postOK = s.pack == "medium" && !fm.fileExists(atPath: old.path)

        check("missing target with LastbookData.old-* and corrupt pack-pending.json fails closed, then resolveCorruptPending preserves old and unblocks stage & deleteOld",
              failClosedOK && delRefused && stageRefused && resolvedOK && postOK,
              "fc=\(failClosedOK) delRef=\(delRefused) stgRef=\(stageRefused) res=\(resolvedOK) post=\(postOK)")
    }

    // 11j: End-to-end resolveCorruptPending with stranded DE-BE.sqlite in work/unpack, move-failure safety,
    //      oldLibraries/deleteOld integration, and refusal on valid .pendingRecovery
    do {
        let target = try library("resolve-corrupt-e2e", pack: "small", map: "base")
        let settings = here.appendingPathComponent("resolve-corrupt-e2e-settings")
        try fm.createDirectory(at: settings, withIntermediateDirectories: true)
        try writeSized(target.appendingPathComponent("derived/geo/addresses/CA.sqlite"), prefix: origPrefix, size: pairSpecs[0].size)
        try write(target.appendingPathComponent("derived/geo/addresses/CA.json"), pairSpecs[0].receiptJSON)
        let stranded = ZipInstall.workFolder(target).appendingPathComponent("unpack/LastbookData/derived/geo/addresses/DE-BE.sqlite")
        try write(stranded, "stranded-e2e-berlin")
        let rawCorrupt = "{resolve-corrupt-e2e"
        let pending = PackInstall.pendingFile(settings)
        try write(pending, rawCorrupt)

        Installer.packTargetOverride = target
        Library.shared.useForTesting(target)
        defer { Installer.packTargetOverride = nil; PackInstall.testCarryMove = nil }

        let statusBefore = Installer.status(settings: settings)
        let noticeOK = (statusBefore.corruptPending ?? "").contains("Finish recovery")
            && (statusBefore.corruptPending ?? "").contains("LastbookData.setup/unpack")
            && !(statusBefore.corruptPending ?? "").contains("Application Support")
            && !(statusBefore.corruptPending ?? "").contains("Restart Lastbook")

        // Step 1 failure: moving unpack fails -> throws InstallError.activate, keeping BOTH pending and stranded DE-BE untouched
        PackInstall.testCarryMove = { from, _ in
            if from.lastPathComponent == "unpack" { throw CocoaError(.fileWriteNoPermission) }
            throw CocoaError(.fileWriteUnknown)
        }
        var step1Failed = false
        do { _ = try PackInstall.resolveCorruptPending(target: target, settings: settings) }
        catch InstallError.activate { step1Failed = true }
        PackInstall.testCarryMove = nil
        let intactAfterStep1Fail = step1Failed
            && (try? String(contentsOf: pending, encoding: .utf8)) == rawCorrupt
            && (try? String(contentsOf: stranded, encoding: .utf8)) == "stranded-e2e-berlin"

        // Retry resolveCorruptPending cleanly -> unpack moved to LastbookData.old-recovered-*, pending quarantined
        let resolveMsgWithUnpack = try PackInstall.resolveCorruptPending(target: target, settings: settings)
        let recovered = PackInstall.oldLibraries(target).first { $0.url.lastPathComponent.hasPrefix("LastbookData.old-recovered-") }
        let recoveredStranded = recovered?.url.appendingPathComponent("LastbookData/derived/geo/addresses/DE-BE.sqlite")
        let quarantined = ((try? fm.contentsOfDirectory(atPath: settings.path)) ?? [])
            .filter { $0.hasPrefix("pack-pending.corrupt-") && $0.hasSuffix(".json") }
        let quarantinedBytes = quarantined.first.flatMap { try? String(contentsOf: settings.appendingPathComponent($0), encoding: .utf8) }
        let resolvedOK = recovered != nil
            && (recoveredStranded.flatMap { try? String(contentsOf: $0, encoding: .utf8) }) == "stranded-e2e-berlin"
            && !fm.fileExists(atPath: pending.path)
            && quarantined.count == 1
            && quarantinedBytes == rawCorrupt
            && Installer.status(settings: settings).corruptPending == nil
            && resolveMsgWithUnpack.contains("On My iPad › Lastbook")
            && resolveMsgWithUnpack.contains("Use a LastbookData folder")

        let s = try PackInstall.stage(zip: zip2, target: target, entry: nil, includeVideoCopies: true, settings: settings)
        let stageCleanAndPreserved = s.pack == "medium"
            && (recoveredStranded.flatMap { try? String(contentsOf: $0, encoding: .utf8) }) == "stranded-e2e-berlin"
            && isCertified(target, pairSpecs[0])

        var deletedRecovered = false
        if let recovered {
            try PackInstall.deleteOld(recovered.url, target: target, settings: settings)
            deletedRecovered = !fm.fileExists(atPath: recovered.url.path)
        }

        // Valid .pendingRecovery (switched == false) must NEVER be bypassed by resolveCorruptPending
        let validPending = try writePendingRecord(settings: settings, target: target, newLib: s.newLib, switched: false)
        var validRefused = false
        do { _ = try PackInstall.resolveCorruptPending(target: target, settings: settings) }
        catch InstallError.refused { validRefused = true }
        let validUntouched = validRefused && fm.fileExists(atPath: validPending.path)

        check("resolveCorruptPending preserves unpack in LastbookData.old-recovered-*, handles move failure, unblocks stage/deleteOld, and refuses valid pendingRecovery",
              noticeOK && intactAfterStep1Fail && resolvedOK && stageCleanAndPreserved && deletedRecovered && validUntouched,
              "notice=\(noticeOK) s1fail=\(intactAfterStep1Fail) res=\(resolvedOK) stg=\(stageCleanAndPreserved) del=\(deletedRecovered) valRef=\(validUntouched)")
    }

    // 11k: PackInstall.isRecoveryFolder & needsDeleteConfirmation
    do {
        let base = here.appendingPathComponent("recovery-folder-kind")
        let missingTarget = base.appendingPathComponent("LastbookData")
        let recovered = base.appendingPathComponent("LastbookData.old-recovered-20261231-010000")
        let failed = base.appendingPathComponent("LastbookData.failed")
        let oldBackup = base.appendingPathComponent("LastbookData.old-20261230")
        let recOK = PackInstall.isRecoveryFolder(recovered, target: missingTarget)
            && PackInstall.isRecoveryFolder(failed, target: missingTarget)
            && !PackInstall.isRecoveryFolder(oldBackup, target: missingTarget)
            && !PackInstall.isRecoveryFolder(missingTarget, target: missingTarget)
        check("PackInstall.isRecoveryFolder distinguishes recovery/failed folders from ordinary earlier backups", recOK)

        let missingNeedsConfirm = PackInstall.needsDeleteConfirmation(oldBackup, target: missingTarget)
            && PackInstall.needsDeleteConfirmation(recovered, target: missingTarget)
            && PackInstall.needsDeleteConfirmation(failed, target: missingTarget)
        let validTarget = try library("confirm-valid-target", pack: "small", map: "base")
        let vBase = validTarget.deletingLastPathComponent()
        let vOld = vBase.appendingPathComponent("LastbookData.old-20261230")
        let vRec = vBase.appendingPathComponent("LastbookData.old-recovered-20261231-010000")
        let vFailed = vBase.appendingPathComponent("LastbookData.failed")
        let validTargetBehavior = !PackInstall.needsDeleteConfirmation(vOld, target: validTarget)
            && PackInstall.needsDeleteConfirmation(vRec, target: validTarget)
            && PackInstall.needsDeleteConfirmation(vFailed, target: validTarget)
        check("PackInstall.needsDeleteConfirmation protects ordinary .old-* backups when target is missing and always protects recovery/failed folders",
              missingNeedsConfirm && validTargetBehavior, "missing=\(missingNeedsConfirm) valid=\(validTargetBehavior)")
    }
}

print("")
print("passed \(passed)  known gaps \(gaps.count)  unexpected \(unexpected.count)")
for u in unexpected { print("  unexpected: \(u)") }
exit(unexpected.isEmpty ? 0 : 1)
