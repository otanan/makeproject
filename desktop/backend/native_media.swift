// Local media decoder. It creates only bounded preview pixels and never changes
// source files. CoreGraphics/ImageIO ship with macOS; no GUI or network is used.
import Foundation
import CoreGraphics
import ImageIO

struct PreviewFailure: Error {
    let message: String
}

func fail(_ message: String) throws -> Never {
    throw PreviewFailure(message: message)
}

func boundedSize(_ width: Double, _ height: Double, edge: Int) throws -> (Int, Int) {
    guard width.isFinite, height.isFinite, width > 0, height > 0,
          width <= 1_000_000_000, height <= 1_000_000_000 else {
        try fail("This file has invalid image dimensions.")
    }
    let scale = min(Double(edge) / max(width, height), sqrt(4_000_000 / (width * height)))
    return (max(1, Int((width * scale).rounded())), max(1, Int((height * scale).rounded())))
}

func pngData(_ image: CGImage) throws -> Data {
    let data = NSMutableData()
    guard let destination = CGImageDestinationCreateWithData(data, "public.png" as CFString, 1, nil) else {
        try fail("The preview image could not be prepared.")
    }
    CGImageDestinationAddImage(destination, image, nil)
    guard CGImageDestinationFinalize(destination) else {
        try fail("The preview image could not be encoded.")
    }
    return data as Data
}

func boundedPNG(_ source: CGImage) throws -> (Data, CGImage) {
    var image = source
    var data = try pngData(image)
    while data.count > 6 * 1024 * 1024 {
        guard let context = CGContext(data: nil, width: max(1, image.width * 3 / 4),
                                      height: max(1, image.height * 3 / 4),
                                      bitsPerComponent: 8, bytesPerRow: 0,
                                      space: CGColorSpaceCreateDeviceRGB(),
                                      bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else {
            try fail("This image is too large to preview.")
        }
        context.interpolationQuality = .high
        context.draw(image, in: CGRect(x: 0, y: 0, width: context.width, height: context.height))
        guard let smaller = context.makeImage() else {try fail("This image could not be resized.")}
        image = smaller
        data = try pngData(image)
    }
    return (data, image)
}

func render(_ arguments: [String]) throws -> [String: Any] {
    guard arguments.count == 5, let pageNumber = Int(arguments[3]),
          let requestedEdge = Int(arguments[4]), pageNumber > 0 else {
        try fail("Invalid preview request.")
    }
    let url = URL(fileURLWithPath: arguments[1])
    let edge = min(2400, max(64, requestedEdge))
    let image: CGImage
    let width: Double
    let height: Double
    let pageCount: Int
    let kind: String
    if arguments[2] == "pdf" {
        guard let document = CGPDFDocument(url as CFURL) else {
            try fail("This PDF could not be displayed. The file may be damaged or unsupported.")
        }
        guard !document.isEncrypted || document.isUnlocked else {
            try fail("This PDF is password protected. Open an unlocked copy to preview it.")
        }
        pageCount = document.numberOfPages
        guard pageNumber <= pageCount, let page = document.page(at: pageNumber) else {
            try fail("That PDF page is not available.")
        }
        let bounds = page.getBoxRect(.cropBox)
        let rotated = abs(page.rotationAngle) % 180 != 0
        width = rotated ? bounds.height : bounds.width
        height = rotated ? bounds.width : bounds.height
        let (pixelsWide, pixelsHigh) = try boundedSize(width, height, edge: edge)
        guard let context = CGContext(data: nil, width: pixelsWide, height: pixelsHigh,
                                      bitsPerComponent: 8, bytesPerRow: 0,
                                      space: CGColorSpaceCreateDeviceRGB(),
                                      bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else {
            try fail("This PDF page is too large to preview.")
        }
        let target = CGRect(x: 0, y: 0, width: pixelsWide, height: pixelsHigh)
        context.setFillColor(CGColor(gray: 1, alpha: 1))
        context.fill(target)
        // CoreGraphics' page transform centers without enlarging a small page.
        // Apply preview resolution explicitly, then map its logical page box.
        context.scaleBy(x: Double(pixelsWide) / width, y: Double(pixelsHigh) / height)
        context.concatenate(page.getDrawingTransform(.cropBox, rect: CGRect(x: 0, y: 0, width: width, height: height), rotate: 0, preserveAspectRatio: true))
        context.drawPDFPage(page)
        guard let rendered = context.makeImage() else {
            try fail("This PDF page could not be displayed.")
        }
        image = rendered
        kind = "pdf"
    } else {
        guard pageNumber == 1 else {try fail("This image has only one preview page.")}
        guard let source = CGImageSourceCreateWithURL(url as CFURL, [kCGImageSourceShouldCache: false] as CFDictionary),
              CGImageSourceGetCount(source) > 0 else {
            try fail("This image could not be displayed. The file may be damaged or unsupported.")
        }
        let index = CGImageSourceGetPrimaryImageIndex(source)
        guard let properties = CGImageSourceCopyPropertiesAtIndex(source, index, nil) as? [CFString: Any],
              let sourceWidth = properties[kCGImagePropertyPixelWidth] as? NSNumber,
              let sourceHeight = properties[kCGImagePropertyPixelHeight] as? NSNumber else {
            try fail("This image has no readable dimensions.")
        }
        let orientation = (properties[kCGImagePropertyOrientation] as? NSNumber)?.intValue ?? 1
        width = (5...8).contains(orientation) ? sourceHeight.doubleValue : sourceWidth.doubleValue
        height = (5...8).contains(orientation) ? sourceWidth.doubleValue : sourceHeight.doubleValue
        let (pixelsWide, pixelsHigh) = try boundedSize(width, height, edge: edge)
        let options: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: max(pixelsWide, pixelsHigh),
            kCGImageSourceShouldCacheImmediately: true,
        ]
        guard let rendered = CGImageSourceCreateThumbnailAtIndex(source, index, options as CFDictionary) else {
            try fail("This image could not be decoded. The file may be damaged or unsupported.")
        }
        image = rendered
        kind = "image"
        pageCount = 1
    }
    let (data, boundedImage) = try boundedPNG(image)
    return ["kind": kind, "width": width, "height": height,
            "page": pageNumber, "pageCount": pageCount,
            "pixelWidth": boundedImage.width, "pixelHeight": boundedImage.height,
            "dataUrl": "data:image/png;base64,\(data.base64EncodedString())"]
}

let result: [String: Any]
do {
    result = try autoreleasepool {try render(CommandLine.arguments)}
} catch let error as PreviewFailure {
    result = ["error": error.message]
} catch {
    result = ["error": "This file could not be previewed."]
}
do {
    let data = try JSONSerialization.data(withJSONObject: result, options: [.sortedKeys])
    FileHandle.standardOutput.write(data)
    FileHandle.standardOutput.write(Data([10]))
} catch {
    FileHandle.standardOutput.write(Data("{\"error\":\"The preview response could not be encoded.\"}\n".utf8))
}
