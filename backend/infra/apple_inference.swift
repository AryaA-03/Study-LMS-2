import Foundation
import FoundationModels

struct StudyRequest: Decodable {
    let prompt: String
    let instructions: String?
    let temperature: Double
    let maxTokens: Int
    let groundedQA: Bool?
}

guard SystemLanguageModel.default.isAvailable else { exit(2) }
do {
    let input = try JSONDecoder().decode(StudyRequest.self, from: FileHandle.standardInput.readDataToEndOfFile())
    let session = LanguageModelSession(instructions: input.instructions ?? "Use the supplied study material.")
    let options = GenerationOptions(temperature: input.temperature, maximumResponseTokens: input.maxTokens)
    let answer: String
    if input.groundedQA == true {
        let point = DynamicGenerationSchema(name: "Point", properties: [
            .init(name: "answer", description: "Concise explanation", schema: .init(type: String.self)),
            .init(name: "passage", description: "Printed passage number", schema: .init(type: String.self)),
            .init(name: "quote", description: "Exact continuous quote", schema: .init(type: String.self))
        ])
        let root = DynamicGenerationSchema(name: "StudyAnswer", properties: [
            .init(name: "points", description: "Empty when unsupported",
                  schema: .init(arrayOf: .init(referenceTo: "Point"), maximumElements: 6))
        ])
        let schema = try GenerationSchema(root: root, dependencies: [point])
        let response = try await session.respond(to: input.prompt, schema: schema,
                                                 includeSchemaInPrompt: false, options: options)
        guard response.content.isComplete else { exit(4) }
        answer = response.content.jsonString
    } else {
        answer = try await session.respond(to: input.prompt, options: options).content
    }
    FileHandle.standardOutput.write(try JSONEncoder().encode(answer))
} catch {
    // Keep prompt contents and system error details out of application logs.
    exit(3)
}
