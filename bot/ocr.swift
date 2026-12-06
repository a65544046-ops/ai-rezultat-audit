import Foundation
import Vision
import AppKit
import PDFKit
import CoreGraphics

func recognize(_ image: CGImage) -> String {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["ru-RU", "en-US"]
    request.usesLanguageCorrection = true
    let handler = VNImageRequestHandler(cgImage: image, options: [:])
    do { try handler.perform([request]) } catch { return "" }
    guard let observations = request.results else { return "" }
    var lines: [String] = []
    for observation in observations {
        if let candidate = observation.topCandidates(1).first { lines.append(candidate.string) }
    }
    return lines.joined(separator: "\n")
}

func upscale(_ image: CGImage, minWidth: Int = 1600) -> CGImage {
    if image.width >= minWidth {
        return image
    }
    let scale = CGFloat(minWidth) / CGFloat(image.width)
    let width = Int(CGFloat(image.width) * scale)
    let height = Int(CGFloat(image.height) * scale)
    guard let context = CGContext(
        data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
        space: CGColorSpaceCreateDeviceRGB(),
        bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
    ) else { return image }
    context.interpolationQuality = .high
    context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
    return context.makeImage() ?? image
}

func render(_ page: PDFPage, scale: CGFloat = 2.0) -> CGImage? {
    let rect = page.bounds(for: .mediaBox)
    let width = Int(rect.width * scale)
    let height = Int(rect.height * scale)
    guard width > 0, height > 0 else { return nil }
    guard let context = CGContext(
        data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
        space: CGColorSpaceCreateDeviceRGB(),
        bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
    ) else { return nil }
    context.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: 1))
    context.fill(CGRect(x: 0, y: 0, width: width, height: height))
    context.scaleBy(x: scale, y: scale)
    page.draw(with: .mediaBox, to: context)
    return context.makeImage()
}

let args = CommandLine.arguments
guard args.count > 1 else {
    FileHandle.standardError.write("usage: ocr <file>".data(using: .utf8)!)
    exit(2)
}
let path = args[1]

if path.lowercased().hasSuffix(".pdf"), let doc = PDFDocument(url: URL(fileURLWithPath: path)) {
    for index in 0..<doc.pageCount {
        if let page = doc.page(at: index), let image = render(page) {
            print(recognize(image))
        }
    }
} else if let image = NSImage(contentsOfFile: path),
          let cg = image.cgImage(forProposedRect: nil, context: nil, hints: nil) {
    print(recognize(upscale(cg)))
} else {
    FileHandle.standardError.write("cannot read file".data(using: .utf8)!)
    exit(1)
}
