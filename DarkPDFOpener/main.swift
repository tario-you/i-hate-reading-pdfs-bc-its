// Dark PDF: the default PDF opener. A light PDF opens in Preview as a dark
// copy (vector_invert_pdf_for_preview.py); a dark one opens as it is.
//
//   DarkPDF --check FILE.pdf   print page lightness and the decision
//   DarkPDF --install          make this app the default PDF opener
//   DarkPDF --uninstall        give PDFs back to Preview

import AppKit
import CryptoKit
import PDFKit
import UniformTypeIdentifiers

let preview = URL(fileURLWithPath: "/System/Applications/Preview.app")
let support = FileManager.default.homeDirectoryForCurrentUser
    .appendingPathComponent("Library/Application Support/DarkPDF")
let python = support.appendingPathComponent("venv/bin/python")
let lightThreshold = 0.5
// Page shade: lighter than Preview's dark gutter (26/255) so page edges and margins show.
let converterArgs = ["--background-gray", "0.18", "--foreground-gray", "0.96"]

func log(_ line: String) {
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

/// Dark copy kept per source file and converter version, so reopening
/// is instant and notes made in the copy stay.
func darkCopy(of source: URL) throws -> URL {
    let fm = FileManager.default
    guard let script = Bundle.main.url(forResource: "vector_invert_pdf_for_preview", withExtension: "py")
    else { throw NSError(domain: "DarkPDF", code: 1, userInfo: [NSLocalizedDescriptionKey: "converter missing from app"]) }
    let attrs = try fm.attributesOfItem(atPath: source.path)
    let size = (attrs[.size] as? NSNumber)?.int64Value ?? 0
    let mtime = (attrs[.modificationDate] as? Date)?.timeIntervalSince1970 ?? 0
    var hasher = SHA256()
    hasher.update(data: Data("\(source.path)|\(size)|\(mtime)|\(converterArgs)".utf8))
    hasher.update(data: (try? Data(contentsOf: script)) ?? Data())
    let key = hasher.finalize().prefix(8).map { String(format: "%02x", $0) }.joined()
    let dir = support.appendingPathComponent("copies/\(key)")
    let output = dir.appendingPathComponent(source.lastPathComponent)
    if fm.fileExists(atPath: output.path) { return output }

    try fm.createDirectory(at: dir, withIntermediateDirectories: true)
    // The converter reads a copy this app made, so it needs no folder access of its own.
    let input = dir.appendingPathComponent(".source.pdf")
    let partial = dir.appendingPathComponent(".partial.pdf")
    try? fm.removeItem(at: input)
    try? fm.removeItem(at: partial)
    try fm.copyItem(at: source, to: input)
    defer { try? fm.removeItem(at: input) }

    let task = Process()
    task.executableURL = python
    task.arguments = [script.path, input.path, partial.path] + converterArgs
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
        let tail = String(decoding: stderr.suffix(400), as: UTF8.self)
        throw NSError(domain: "DarkPDF", code: Int(task.terminationStatus),
                      userInfo: [NSLocalizedDescriptionKey: "converter failed: \(tail)"])
    }
    try fm.moveItem(at: partial, to: output)
    return output
}

/// The file Preview should show for `source`.
func target(for source: URL) -> URL {
    let started = Date()
    guard let light = lightness(of: source) else {
        log("open-as-is unreadable-or-locked \(source.path)")
        return source
    }
    guard light > lightThreshold else {
        log(String(format: "open-as-is dark=%.2f %@", light, source.path))
        return source
    }
    do {
        let copy = try darkCopy(of: source)
        log(String(format: "dark light=%.2f %.2fs %@ -> %@",
                   light, Date().timeIntervalSince(started), source.path, copy.path))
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
        // Launched without a file (e.g. from Finder): nothing to do.
        DispatchQueue.main.asyncAfter(deadline: .now() + 5) {
            if !self.opened && self.inFlight == 0 { NSApp.terminate(nil) }
        }
    }

    func application(_ application: NSApplication, open urls: [URL]) {
        opened = true
        for url in urls {
            inFlight += 1
            DispatchQueue.global(qos: .userInitiated).async {
                let file = target(for: url)
                DispatchQueue.main.async {
                    NSWorkspace.shared.open([file], withApplicationAt: preview,
                                            configuration: NSWorkspace.OpenConfiguration()) { _, error in
                        if let error { log("preview-error \(error.localizedDescription) \(file.path)") }
                        DispatchQueue.main.async {
                            self.inFlight -= 1
                            if self.inFlight == 0 {
                                // Linger briefly in case more files arrive in a second open event.
                                DispatchQueue.main.asyncAfter(deadline: .now() + 2) {
                                    if self.inFlight == 0 { NSApp.terminate(nil) }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

func setDefault(_ app: URL) -> Int32 {
    var status: Int32 = 0
    let done = DispatchSemaphore(value: 0)
    NSWorkspace.shared.setDefaultApplication(at: app, toOpen: .pdf) { error in
        if let error { print("error: \(error.localizedDescription)"); status = 1 }
        done.signal()
    }
    while done.wait(timeout: .now()) == .timedOut {
        RunLoop.current.run(until: Date().addingTimeInterval(0.05))
    }
    let now = NSWorkspace.shared.urlForApplication(toOpen: .pdf)?.path ?? "none"
    print("default PDF opener: \(now)")
    return status
}

let args = CommandLine.arguments
if args.count >= 3 && args[1] == "--check" {
    let url = URL(fileURLWithPath: args[2])
    if let light = lightness(of: url) {
        print(String(format: "lightness %.3f -> %@", light, light > lightThreshold ? "dark copy" : "open as is"))
        exit(0)
    }
    print("unreadable or locked -> open as is")
    exit(0)
} else if args.count >= 2 && args[1] == "--install" {
    exit(setDefault(Bundle.main.bundleURL))
} else if args.count >= 2 && args[1] == "--uninstall" {
    exit(setDefault(preview))
}

let app = NSApplication.shared
let delegate = Opener()
app.delegate = delegate
app.run()
