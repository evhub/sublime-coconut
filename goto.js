// Answering "Go to Definition" and the other commands like it while the language server is starting or restarting. The
// language client only registers its own providers once the server has started, and until then VS Code would say that
// there's no definition to go to (which looks like the command doesn't work at all, since going to a definition is often
// the first thing to do in a file).
//
// Nothing here needs VS Code to be loaded, so it can be unit tested (test/unit).

"use strict";

// the vscode.languages function that registers a provider, the provider's method, the request that the server answers,
// and the language client's method that converts the result
const REQUESTS = [
    ["registerDefinitionProvider", "provideDefinition", "textDocument/definition", "asDefinitionResult"],
    ["registerDeclarationProvider", "provideDeclaration", "textDocument/declaration", "asDeclarationResult"],
    ["registerTypeDefinitionProvider", "provideTypeDefinition", "textDocument/typeDefinition", "asDefinitionResult"],
    ["registerImplementationProvider", "provideImplementation", "textDocument/implementation", "asDefinitionResult"],
    ["registerReferenceProvider", "provideReferences", "textDocument/references", "asReferences"],
];

// Register providers for selector that, only while getStarting() returns a promise, wait for it and then send the request
// through the client that getClient(document) returns (null if the server couldn't be started or isn't for that document). Returns
// their disposables.
function registerWhileStarting(languages, selector, getStarting, getClient) {
    return REQUESTS.map(([register, provide, request, convert]) => languages[register](selector, {
        async [provide](document, position, ...rest) {
            const token = rest[rest.length - 1];
            if (getStarting() === null) {
                return undefined;  // the client's own providers answer
            }
            while (getStarting() !== null) {
                await getStarting();
            }
            const client = getClient(document);
            if (client === null || token.isCancellationRequested) {
                return undefined;
            }
            const converter = client.code2ProtocolConverter;
            const params = request === "textDocument/references"
                ? converter.asReferenceParams(document, position, rest[0])
                : converter.asTextDocumentPositionParams(document, position);
            const result = await client.sendRequest(request, params, token);
            return token.isCancellationRequested ? undefined : client.protocol2CodeConverter[convert](result, token);
        },
    }));
}

module.exports = { registerWhileStarting };
