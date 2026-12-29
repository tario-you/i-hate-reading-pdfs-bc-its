// Dark PDF: the default opener for PDFs, images and MP4/MOV videos. A light one
// opens as a dark copy, saved next to the original as NAME.dark.EXT; a dark one
// and a real-life photo open as they are.
// Finder's right-click menu also gets "Open in Light Mode" and "Open in Dark
// Mode" (NSServices in Info.plist).
//
//   DarkPDF --check FILE...    print what was read and the decision
//   DarkPDF --make FILE...     make the dark copies without opening them
//   DarkPDF --install          make this app the default opener
//   DarkPDF --uninstall        give the files back to Preview and QuickTime Player

import AppKit
import CryptoKit
import PDFKit
import UniformTypeIdentifiers

let preview = URL(fileURLWithPath: "/System/Applications/Preview.app")
let quickTime = URL(fileURLWithPath: "/System/Applications/QuickTime Player.app")
let openedTypes: [(UTType, URL)] = [.pdf, .png, .jpeg, .webP, .gif, .tiff, .bmp, .heic].map { ($0, preview) }
    + [.mpeg4Movie, .quickTimeMovie].map { ($0, quickTime) }
/// A video still converting after this long opens as it is; its dark copy is there next time.
let videoPatience = 3.0
let support = FileManager.default.homeDirectoryForCurrentUser
    .appendingPathComponent("Library/Application Support/DarkPDF")
let python = support.appendingPathComponent("venv/bin/python")
let lightThreshold = 0.5

enum Look: String {
    case dark, light

    var converterArgs: [String] {
        switch self {
        // Page shade: lighter than Preview's dark gutter (26/255) so page edges and margins show.
        case .dark: return ["--background-gray", "0.18", "--foreground-gray", "0.96"]
        // Plain inversion, for PDFs that are dark to begin with.
        case .light: return ["--background-gray", "0", "--foreground-gray", "1"]
        }
    }
}

let logLock = NSLock()

func log(_ line: String) {
    logLock.lock()  // several files at once would overwrite each other's lines
    defer { logLock.unlock() }
    try? FileManager.default.createDirectory(at: support, withIntermediateDirectories: true)
    let url = support.appendingPathComponent("dark-pdf.log")
    let stamp = ISO8601DateFormatter().string(from: Date())
    let data = Data("\(stamp) \(line)\n".utf8)
    if let handle = try? FileHandle(forWritingTo: url) {
        handle.seekToEndOfFile()
        handle.write(data)
        try? handle.close()
    } else {
        try? data.write(to: url)
    }
}

/// Mean luminance (0 black, 1 white) of a page drawn on white paper.
func luminance(of page: PDFPage) -> Double {
    let side = 96
    guard let ctx = CGContext(
        data: nil, width: side, height: side, bitsPerComponent: 8, bytesPerRow: side,
        space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.none.rawValue)
    else { return 1 }
    let rect = CGRect(x: 0, y: 0, width: side, height: side)
    ctx.setFillColor(gray: 1, alpha: 1)
    ctx.fill(rect)
    let thumb = page.thumbnail(of: CGSize(width: side, height: side), for: .cropBox)
    if let image = thumb.cgImage(forProposedRect: nil, context: nil, hints: nil) {
        ctx.draw(image, in: rect)
    }
    guard let pixels = ctx.data?.bindMemory(to: UInt8.self, capacity: side * side) else { return 1 }
    var sum = 0
    for i in 0..<(side * side) { sum += Int(pixels[i]) }
    return Double(sum) / Double(side * side * 255)
}

/// Median lightness of up to five pages spread through the document.
func lightness(of url: URL) -> Double? {
    guard let doc = PDFDocument(url: url), !doc.isLocked, doc.pageCount > 0 else { return nil }
    let count = doc.pageCount
    let samples = min(5, count)
    let indexes = Set((0..<samples).map { samples == 1 ? 0 : $0 * (count - 1) / (samples - 1) })
    let values = indexes.sorted().compactMap { doc.page(at: $0) }.map(luminance).sorted()
    return values.isEmpty ? nil : values[values.count / 2]
}

func stamp(_ url: URL) throws -> (size: Int64, modified: Double) {
    let attrs = try FileManager.default.attributesOfItem(atPath: url.path)
    return ((attrs[.size] as? NSNumber)?.int64Value ?? 0,
            (attrs[.modificationDate] as? Date)?.timeIntervalSince1970 ?? 0)
}

func hash(_ parts: Data...) -> String {
    var hasher = SHA256()
    parts.forEach { hasher.update(data: $0) }
    return hasher.finalize().prefix(8).map { String(format: "%02x", $0) }.joined()
}

/// What makes a copy: the converter script for PDFs, a plain inversion for the rest.
func recipe(_ kind: Kind, _ look: Look) throws -> Data {
    guard kind == .pdf else { return Data("invert-1".utf8) }
    guard let script = converter else { throw failure("converter missing from app") }
    return try Data("\(look.converterArgs)".utf8) + Data(contentsOf: script)
}

let converter = Bundle.main.url(forResource: "vector_invert_pdf_for_preview", withExtension: "py")

func convertPDF(_ input: URL, to output: URL, look: Look) throws {
    guard let script = converter else { throw failure("converter missing from app") }
    let task = Process()
    task.executableURL = python
    task.arguments = [script.path, input.path, output.path] + look.converterArgs
    // Apps start with a bare PATH; potrace and jbig2dec (scanned pages) live in Homebrew.
    var env = ProcessInfo.processInfo.environment
    env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
    task.environment = env
    let errors = Pipe()
    task.standardError = errors
    task.standardOutput = FileHandle.nullDevice
    try task.run()
    let stderr = errors.fileHandleForReading.readDataToEndOfFile()
    task.waitUntilExit()
    guard task.terminationStatus == 0 else {
        throw failure("converter failed: \(String(decoding: stderr.suffix(400), as: UTF8.self))")
    }
}

/// Copy in the app's own folder, kept per source file and converter version: light copies,
/// and dark ones for files whose folder cannot take a copy.
func libraryCopy(of source: URL, kind: Kind, look: Look) throws -> URL {
    let (size, modified) = try stamp(source)
    let version = kind == .pdf ? "\(look.converterArgs)" : "\(look.rawValue)"
    let body = kind == .pdf ? converter.flatMap { try? Data(contentsOf: $0) } ?? Data() : try recipe(kind, look)
    let key = hash(Data("\(source.path)|\(size)|\(modified)|\(version)".utf8), body)
    let name = kind == .image
        ? source.deletingPathExtension().lastPathComponent + "." + outputExtension(source) : source.lastPathComponent
    return support.appendingPathComponent("copies/\(key)/\(name)")
}

func outputExtension(_ source: URL) -> String {
    let type = UTType(filenameExtension: source.pathExtension)
    guard Kind(source) == .image, outputType(for: source) != type else { return source.pathExtension }
    return outputType(for: source).preferredFilenameExtension ?? "png"
}

/// Convert in the app's own folder, then put the finished file at `output`.
func make(_ source: URL, kind: Kind, look: Look, at output: URL, replacing: Bool = false) throws {
    let fm = FileManager.default
    let work = support.appendingPathComponent("work/\(UUID().uuidString)")
    try fm.createDirectory(at: work, withIntermediateDirectories: true)
    defer { try? fm.removeItem(at: work) }
    let input = work.appendingPathComponent("source.\(source.pathExtension)")
    let partial = work.appendingPathComponent("partial.\(output.pathExtension)")
    // The converter reads a copy this app made, so it needs no folder access of its own.
    try fm.copyItem(at: source, to: input)
    switch kind {
    case .pdf: try convertPDF(input, to: partial, look: look)
    case .image: try invertImage(input, to: partial, as: outputType(for: source))
    case .video: try invertVideo(input, to: partial)
    }
    try fm.createDirectory(at: output.deletingLastPathComponent(), withIntermediateDirectories: true)
    if replacing { _ = try fm.replaceItemAt(output, withItemAt: partial) } else { try fm.moveItem(at: partial, to: output) }
}

// A dark copy carries a note of what it was made from, so this app only ever replaces
// its own copies, and never one he has written on.
let markName = "com.tarioyou.DarkPDF"

struct Mark: Codable {
    var source: String, size: Int64, modified: Double, recipe: String, written: Double
}

func mark(on url: URL) -> Mark? {
    var buffer = [UInt8](repeating: 0, count: 4096)
    let count = getxattr(url.path, markName, &buffer, buffer.count, 0, 0)
    return count > 0 ? try? JSONDecoder().decode(Mark.self, from: Data(buffer[0..<count])) : nil
}

func setMark(_ mark: Mark, on url: URL) {
    guard let data = try? JSONEncoder().encode(mark) else { return }
    _ = data.withUnsafeBytes { setxattr(url.path, markName, $0.baseAddress, data.count, 0, 0) }
}

/// Mail attachments, app caches and temporary files have no folder of his to save into.
func hasOwnFolder(_ source: URL) -> Bool {
    let path = source.resolvingSymlinksInPath().path
    let library = FileManager.default.homeDirectoryForCurrentUser.path + "/Library/"
    if path.hasPrefix(library) {
        return ["Mobile Documents/", "CloudStorage/"].contains { path.hasPrefix(library + $0) }
    }
    return !path.hasPrefix("/private/var/folders/") && !path.hasPrefix("/var/folders/")
}

/// The dark copy next to `source`, made if it is missing or out of date.
func darkBeside(_ source: URL, kind: Kind) throws -> URL {
    let fm = FileManager.default
    let (size, modified) = try stamp(source)
    let recipe = hash(try recipe(kind, .dark))
    let base = source.deletingPathExtension().lastPathComponent
    for number in 1...99 {
        let name = "\(base).dark\(number == 1 ? "" : " \(number)").\(outputExtension(source))"
        let output = source.deletingLastPathComponent().appendingPathComponent(name)
        var replacing = false
        if fm.fileExists(atPath: output.path) {
            let written = try stamp(output).modified
            guard let old = mark(on: output) else {
                if written >= modified, kind == .pdf { return output }  // saved over by another app
                continue
            }
            guard old.source == source.lastPathComponent else { continue }
            let current = old.size == size && old.modified == modified
            let edited = abs(old.written - written) > 0.001
            if current && (edited || old.recipe == recipe) { return output }
            if edited { continue }
            replacing = true
        }
        let library = try libraryCopy(of: source, kind: kind, look: .dark)
        if !replacing, fm.fileExists(atPath: library.path) {
            try fm.copyItem(at: library, to: output)  // made by an earlier version; may hold his notes
        } else {
            try make(source, kind: kind, look: .dark, at: output, replacing: replacing)
        }
        setMark(Mark(source: source.lastPathComponent, size: size, modified: modified, recipe: recipe,
                     written: try stamp(output).modified), on: output)
        return output
    }
    throw failure("no free name for a dark copy")
}

func converted(_ source: URL, kind: Kind, look: Look) throws -> URL {
    if look == .dark && hasOwnFolder(source) {
        do { return try darkBeside(source, kind: kind) } catch {
            log("not-beside error=\(error.localizedDescription) \(source.path)")
        }
    }
    let output = try libraryCopy(of: source, kind: kind, look: look)
    if !FileManager.default.fileExists(atPath: output.path) { try make(source, kind: kind, look: look, at: output) }
    return output
}

/// The original of a dark copy this app saved.
func original(of copy: URL) -> URL? {
    guard let name = mark(on: copy)?.source else { return nil }
    let url = copy.deletingLastPathComponent().appendingPathComponent(name)
    return FileManager.default.fileExists(atPath: url.path) ? url : nil
}

func read(_ source: URL, _ kind: Kind) -> Reading? {
    switch kind {
    case .pdf: return lightness(of: source).map { Reading(light: $0) }
    case .image: return imageReading(source)
    case .video: return videoReading(source)
    }
}

/// The file to show for `source` in the wanted look. `asked`: he picked the look himself,
/// so a photo is inverted too.
func target(for source: URL, look: Look, asked: Bool = false) -> URL {
    let started = Date()
    if look == .light, let first = original(of: source) { return first }
    guard let kind = Kind(source), let found = read(source, kind) else {
        log("open-as-is unreadable-or-locked \(source.path)")
        return source
    }
    let light = found.light
    let already: Look = light > lightThreshold ? .light : .dark
    guard already != look else {
        log(String(format: "open-as-is %@=%.2f %@", already.rawValue, light, source.path))
        return source
    }
    if kind != .pdf && !asked && found.isPhoto {
        log(String(format: "open-as-is photo soft=%.2f ink=%.2f %@", found.soft, found.ink, source.path))
        return source
    }
    do {
        let copy = try converted(source, kind: kind, look: look)
        log(String(format: "%@ light=%.2f %.2fs %@ -> %@",
                   look.rawValue, light, Date().timeIntervalSince(started), source.path, copy.path))
        return copy
    } catch {
        log("open-as-is error=\(error.localizedDescription) \(source.path)")
        return source
    }
}

final class Opener: NSObject, NSApplicationDelegate {
    var inFlight = 0
    var opened = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.servicesProvider = self
        // Launched without a file (e.g. from Finder): nothing to do.
        DispatchQueue.main.asyncAfter(deadline: .now() + 5) {
            if !self.opened && self.inFlight == 0 { NSApp.terminate(nil) }
        }
    }

    func application(_ application: NSApplication, open urls: [URL]) {
        open(urls, as: .dark)
    }

    // Finder's right-click actions; the names are NSMessage in Info.plist.
    @objc func openLight(_ pasteboard: NSPasteboard, userData: String?, error: AutoreleasingUnsafeMutablePointer<NSString>) {
        open(files(on: pasteboard), as: .light, asked: true)
    }

    @objc func openDark(_ pasteboard: NSPasteboard, userData: String?, error: AutoreleasingUnsafeMutablePointer<NSString>) {
        open(files(on: pasteboard), as: .dark, asked: true)
    }

    func files(on pasteboard: NSPasteboard) -> [URL] {
        pasteboard.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) as? [URL] ?? []
    }

    func open(_ urls: [URL], as look: Look, asked: Bool = false) {
        guard !urls.isEmpty else { return }
        opened = true
        // Images opened together share one Preview window, as they do without this app.
        let images = urls.filter { Kind($0) == .image }
        if !images.isEmpty {
            work {
                var files = images
                DispatchQueue.concurrentPerform(iterations: images.count) { index in
                    let file = target(for: images[index], look: look, asked: asked)
                    DispatchQueue.main.sync { files[index] = file }
                }
                DispatchQueue.main.async { self.show(files, in: preview) }
            }
        }
        for url in urls where Kind(url) != .image {
            let video = Kind(url) == .video
            var shown = false  // main queue only
            func showOnce(_ file: URL) {
                if shown { return }
                shown = true
                show([file], in: video ? quickTime : preview)
            }
            if video { DispatchQueue.main.asyncAfter(deadline: .now() + videoPatience) { showOnce(url) } }
            work {
                let file = target(for: url, look: look, asked: asked)
                DispatchQueue.main.async { showOnce(file) }
            }
        }
    }

    /// Runs off the main queue; the app stays up until every piece is done.
    func work(_ body: @escaping () -> Void) {
        inFlight += 1
        DispatchQueue.global(qos: .userInitiated).async {
            body()
            DispatchQueue.main.async { self.finished() }
        }
    }

    func show(_ files: [URL], in app: URL) {
        inFlight += 1
        NSWorkspace.shared.open(files, withApplicationAt: app, configuration: NSWorkspace.OpenConfiguration()) { _, error in
            if let error { log("open-error \(error.localizedDescription) \(files.map(\.path))") }
            DispatchQueue.main.async { self.finished() }
        }
    }

    func finished() {
        inFlight -= 1
        // Linger briefly in case more files arrive in a second open event.
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) {
            if self.inFlight == 0 { NSApp.terminate(nil) }
        }
    }
}

func setDefaults(_ handler: (URL) -> URL) -> Int32 {
    var status: Int32 = 0
    for (type, player) in openedTypes {
        var done = false
        NSWorkspace.shared.setDefaultApplication(at: handler(player), toOpen: type) { error in
            DispatchQueue.main.async {
                if let error { print("error: \(type.identifier): \(error.localizedDescription)"); status = 1 }
                done = true
            }
        }
        while !done { RunLoop.current.run(until: Date().addingTimeInterval(0.05)) }
        print("\(type.identifier): \(NSWorkspace.shared.urlForApplication(toOpen: type)?.path ?? "none")")
    }
    return status
}

let args = CommandLine.arguments
let files = args.dropFirst(2).map { URL(fileURLWithPath: $0) }
switch args.count >= 2 ? args[1] : "" {
case "--check":
    for file in files {
        guard let kind = Kind(file), let found = read(file, kind) else {
            print("as-is\tunreadable\t\(file.path)")
            continue
        }
        let photo = kind != .pdf && found.isPhoto
        let decision = found.light <= lightThreshold ? "as-is\tdark" : photo ? "as-is\tphoto" : "dark-copy\tlight"
        print("\(decision)\t" + String(format: "%.2f %.2f %.2f", found.light, found.soft, found.ink) + "\t\(file.path)")
    }
    exit(0)
case "--make":
    files.forEach { print(target(for: $0, look: .dark).path) }
    exit(0)
case "--install": exit(setDefaults { _ in Bundle.main.bundleURL })
case "--uninstall": exit(setDefaults { $0 })
default: break
}

let app = NSApplication.shared
let delegate = Opener()
app.delegate = delegate
app.run()
