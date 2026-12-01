import Foundation
import Vision

for file in CommandLine.arguments.dropFirst() {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["zh-Hans", "en-US"]
    let url = URL(fileURLWithPath: file)
    let handler = VNImageRequestHandler(url: url, options: [:])
    do {
        try handler.perform([request])
        let rows = (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }
        let line = [url.lastPathComponent] + rows
        print(line.joined(separator: "\t"))
    } catch {
        FileHandle.standardError.write(Data("\(url.lastPathComponent): \(error)\n".utf8))
    }
}
