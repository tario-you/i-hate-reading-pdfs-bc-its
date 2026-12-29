// Images and videos: tell a digital picture (screenshot, diagram, chat, notes)
// from a real-life photo, and invert the digital ones.

import AVFoundation
import CoreImage
import ImageIO
import UniformTypeIdentifiers

enum Kind {
    case pdf, image, video

    init?(_ url: URL) {
        guard let type = UTType(filenameExtension: url.pathExtension) else { return nil }
        if type.conforms(to: .pdf) { self = .pdf }
        else if type.conforms(to: .image) && !type.conforms(to: .svg) { self = .image }
        else if type.conforms(to: .movie) { self = .video }
        else { return nil }
    }
}

func failure(_ message: String) -> NSError {
    NSError(domain: "DarkPDF", code: 1, userInfo: [NSLocalizedDescriptionKey: message])
}

struct Reading {
    var light = 0.0  // mean luminance, 0 black to 1 white
    var soft = 0.0   // share of blocks with photo-like texture
    var ink = 0.0    // share of blocks with hard edges on a flat ground: text, lines, icons
    var camera = false

    // Measured on 1,030 of his images: screenshots, diagrams, chats and notes sit below 0.30,
    // photos of people and places start at 0.39. Product renders are smooth with almost no ink.
    var isPhoto: Bool { camera || soft >= 0.30 || (ink < 0.045 && soft > ink) }
}

/// Reads 12x12 blocks spread over the image, at up to 2400 px so camera noise is still there.
func reading(of image: CGImage) -> Reading? {
    let scale = min(1, 2400 / Double(max(image.width, image.height)))
    let width = max(1, Int(Double(image.width) * scale)), height = max(1, Int(Double(image.height) * scale))
    let block = 12, columns = width / block, rows = height / block
    guard columns >= 2, rows >= 2,
          let ctx = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: width * 4,
                              space: CGColorSpace(name: CGColorSpace.sRGB)!,
                              bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
    else { return nil }
    let rect = CGRect(x: 0, y: 0, width: width, height: height)
    ctx.setFillColor(red: 1, green: 1, blue: 1, alpha: 1)
    ctx.fill(rect)
    ctx.draw(image, in: rect)
    guard let px = ctx.data?.bindMemory(to: UInt8.self, capacity: width * height * 4) else { return nil }

    let step = max(1, Int((Double(columns * rows) / 6000).squareRoot()))
    let area = block * block
    var blocks = 0, soft = 0, ink = 0, sum = 0
    for row in stride(from: 0, to: rows, by: step) {
        for column in stride(from: 0, to: columns, by: step) {
            var low = (255, 255, 255), high = (0, 0, 0)
            var shades = [Int](repeating: 0, count: 64)
            for y in 0..<block {
                for x in 0..<block {
                    let o = ((row * block + y) * width + column * block + x) * 4
                    let r = Int(px[o]), g = Int(px[o + 1]), b = Int(px[o + 2])
                    low = (min(low.0, r), min(low.1, g), min(low.2, b))
                    high = (max(high.0, r), max(high.1, g), max(high.2, b))
                    let l = (r * 54 + g * 183 + b * 19) >> 8
                    shades[l >> 2] += 1
                    sum += l
                }
            }
            blocks += 1
            let range = max(high.0 - low.0, high.1 - low.1, high.2 - low.2)
            // Flat, or white paper with JPEG fuzz from letters nearby.
            if range <= 4 || min(low.0, low.1, low.2) >= 215 { continue }
            let ground = (0..<63).map { shades[$0] + shades[$0 + 1] }.max()!
            if range < 40 || Double(ground) < 0.45 * Double(area) { soft += 1 } else { ink += 1 }
        }
    }
    let n = Double(blocks)
    return Reading(light: Double(sum) / Double(blocks * area * 255), soft: Double(soft) / n, ink: Double(ink) / n)
}

func imageReading(_ url: URL) -> Reading? {
    guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
          let image = CGImageSourceCreateImageAtIndex(source, CGImageSourceGetPrimaryImageIndex(source), nil),
          var result = reading(of: image)
    else { return nil }
    let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any]
    let tiff = properties?[kCGImagePropertyTIFFDictionary] as? [CFString: Any]
    result.camera = tiff?[kCGImagePropertyTIFFMake] != nil
    return result
}

/// Three frames; the most photo-like one decides, so a clip with any real footage stays as it is.
func videoReading(_ url: URL) -> Reading? {
    let asset = AVURLAsset(url: url)
    let frames = AVAssetImageGenerator(asset: asset)
    frames.appliesPreferredTrackTransform = true
    let readings = [0.1, 0.5, 0.9].compactMap { at -> Reading? in
        let time = CMTimeMultiplyByFloat64(asset.duration, multiplier: at)
        return (try? frames.copyCGImage(at: time, actualTime: nil)).flatMap(reading(of:))
    }
    guard var worst = readings.max(by: { $0.soft < $1.soft }) else { return nil }
    if let photo = readings.first(where: \.isPhoto) { worst = photo }
    worst.light = readings.map(\.light).reduce(0, +) / Double(readings.count)
    return worst
}

/// Formats ImageIO cannot write (WebP) come out as PNG.
func outputType(for source: URL) -> UTType {
    let type = UTType(filenameExtension: source.pathExtension) ?? .png
    let writable = CGImageDestinationCopyTypeIdentifiers() as? [String] ?? []
    return writable.contains(type.identifier) ? type : .png
}

func inverted(_ image: CGImage) -> CGImage? {
    let own = image.colorSpace.flatMap { $0.model == .rgb && $0.supportsOutput ? $0 : nil }
    let width = image.width, height = image.height
    func context(_ space: CGColorSpace) -> CGContext? {
        CGContext(data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: width * 4,
                  space: space, bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
    }
    guard let ctx = own.flatMap(context) ?? context(CGColorSpace(name: CGColorSpace.sRGB)!) else { return nil }
    let rect = CGRect(x: 0, y: 0, width: width, height: height)
    ctx.setFillColor(red: 1, green: 1, blue: 1, alpha: 1)  // transparent parts read as white paper
    ctx.fill(rect)
    ctx.draw(image, in: rect)
    guard let px = ctx.data?.bindMemory(to: UInt32.self, capacity: width * height) else { return nil }
    for i in 0..<(width * height) { px[i] ^= 0x00FF_FFFF }
    return ctx.makeImage()
}

func invertImage(_ input: URL, to output: URL, as type: UTType) throws {
    guard let source = CGImageSourceCreateWithURL(input as CFURL, nil) else { throw failure("unreadable image") }
    // Every frame of a GIF and page of a TIFF; other formats have one picture.
    let many = type == .gif || type == .tiff
    let indexes = many ? Array(0..<CGImageSourceGetCount(source)) : [CGImageSourceGetPrimaryImageIndex(source)]
    guard let destination = CGImageDestinationCreateWithURL(
        output as CFURL, type.identifier as CFString, indexes.count, nil) else { throw failure("cannot write \(type)") }
    if type == .gif, let all = CGImageSourceCopyProperties(source, nil) as? [CFString: Any],
       let gif = all[kCGImagePropertyGIFDictionary] {
        CGImageDestinationSetProperties(destination, [kCGImagePropertyGIFDictionary: gif] as CFDictionary)
    }
    for index in indexes {
        guard let image = CGImageSourceCreateImageAtIndex(source, index, nil), let dark = inverted(image)
        else { throw failure("cannot invert image \(index)") }
        let old = CGImageSourceCopyPropertiesAtIndex(source, index, nil) as? [CFString: Any] ?? [:]
        // Resolution and orientation keep the copy the same size and way up in Preview.
        var new: [CFString: Any] = [kCGImageDestinationLossyCompressionQuality: 0.92]
        for key in [kCGImagePropertyDPIWidth, kCGImagePropertyDPIHeight, kCGImagePropertyOrientation,
                    kCGImagePropertyGIFDictionary] { new[key] = old[key] }
        CGImageDestinationAddImage(destination, dark, new as CFDictionary)
    }
    guard CGImageDestinationFinalize(destination) else { throw failure("cannot write image") }
}

func invertVideo(_ input: URL, to output: URL) throws {
    let asset = AVURLAsset(url: input)
    guard let export = AVAssetExportSession(asset: asset, presetName: AVAssetExportPresetHighestQuality)
    else { throw failure("cannot export video") }
    let plain = CIContext(options: [.workingColorSpace: NSNull()])  // invert the stored values, not linear light
    export.videoComposition = AVMutableVideoComposition(asset: asset) { request in
        request.finish(with: request.sourceImage.applyingFilter("CIColorInvert").cropped(to: request.sourceImage.extent),
                       context: plain)
    }
    export.outputURL = output
    export.outputFileType = input.pathExtension.lowercased() == "mov" ? .mov : .mp4
    let done = DispatchSemaphore(value: 0)
    export.exportAsynchronously { done.signal() }
    done.wait()
    guard export.status == .completed else { throw export.error ?? failure("video export failed") }
}
