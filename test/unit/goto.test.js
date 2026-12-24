// Unit tests for goto.js (run with: node --test test/unit)

"use strict";

const test = require("node:test");
const assert = require("node:assert");
const goto = require("../../goto");

const DOCUMENT = { uri: "file:///main.coco" };
const POSITION = { line: 1, character: 2 };
const NOT_CANCELLED = { isCancellationRequested: false };

// Registers the providers, and returns them by the name of their method, along with what the test can control.
function setup() {
    const state = { providers: {}, starting: null, client: null, requests: [] };
    const register = (selector, provider) => {
        assert.strictEqual(selector, "selector");
        Object.assign(state.providers, provider);
        return "disposable";
    };
    const languages = {
        registerDefinitionProvider: register,
        registerDeclarationProvider: register,
        registerTypeDefinitionProvider: register,
        registerImplementationProvider: register,
        registerReferenceProvider: register,
    };
    const disposables = goto.registerWhileStarting(languages, "selector", () => state.starting, () => state.client);
    assert.deepStrictEqual(disposables, Array(5).fill("disposable"));
    // start (or restart) the server, returning a function that finishes doing that
    state.start = () => {
        let finish;
        state.client = null;
        const starting = new Promise((resolve) => {
            finish = resolve;
        });
        state.starting = starting;
        return (client) => {
            if (state.starting === starting) {
                state.starting = null;
                state.client = client;
            }
            finish();
        };
    };
    state.newClient = () => ({
        code2ProtocolConverter: {
            asTextDocumentPositionParams: (document, position) => ({ uri: document.uri, position }),
            asReferenceParams: (document, position, context) => ({ uri: document.uri, position, context }),
        },
        protocol2CodeConverter: {
            asDefinitionResult: async (result) => ["definition", result],
            asDeclarationResult: async (result) => ["declaration", result],
            asReferences: async (result) => ["references", result],
        },
        sendRequest: async (request, params, token) => {
            state.requests.push([request, params]);
            assert.ok(!token.isCancellationRequested);
            return "result";
        },
    });
    return state;
}

test("requests made while the server is starting are sent once it has started", async () => {
    const state = setup();
    const { providers } = state;
    const finish = state.start();
    const results = [
        providers.provideDefinition(DOCUMENT, POSITION, NOT_CANCELLED),
        providers.provideDeclaration(DOCUMENT, POSITION, NOT_CANCELLED),
        providers.provideTypeDefinition(DOCUMENT, POSITION, NOT_CANCELLED),
        providers.provideImplementation(DOCUMENT, POSITION, NOT_CANCELLED),
        providers.provideReferences(DOCUMENT, POSITION, { includeDeclaration: true }, NOT_CANCELLED),
    ];
    await new Promise((resolve) => setImmediate(resolve));
    assert.deepStrictEqual(state.requests, []);
    finish(state.newClient());
    assert.deepStrictEqual(await Promise.all(results), [
        ["definition", "result"], ["declaration", "result"], ["definition", "result"], ["definition", "result"], ["references", "result"],
    ]);
    const params = { uri: DOCUMENT.uri, position: POSITION };
    assert.deepStrictEqual(state.requests, [
        ["textDocument/definition", params],
        ["textDocument/declaration", params],
        ["textDocument/typeDefinition", params],
        ["textDocument/implementation", params],
        ["textDocument/references", Object.assign({ context: { includeDeclaration: true } }, params)],
    ]);
});

test("the client's own providers answer once the server has started", async () => {
    // (answering too would show everything twice)
    const state = setup();
    state.start()(state.newClient());
    assert.strictEqual(await state.providers.provideDefinition(DOCUMENT, POSITION, NOT_CANCELLED), undefined);
    assert.deepStrictEqual(state.requests, []);
});

test("a restart while the server is starting is waited for as well", async () => {
    const state = setup();
    const finishFirst = state.start();
    const result = state.providers.provideDefinition(DOCUMENT, POSITION, NOT_CANCELLED);
    const finishSecond = state.start();
    finishFirst(null);
    await new Promise((resolve) => setImmediate(resolve));
    assert.deepStrictEqual(state.requests, []);
    finishSecond(state.newClient());
    assert.deepStrictEqual(await result, ["definition", "result"]);
});

test("nothing is found if the server couldn't be started or the request was cancelled", async () => {
    const state = setup();
    let finish = state.start();
    let result = state.providers.provideDefinition(DOCUMENT, POSITION, NOT_CANCELLED);
    finish(null);
    assert.strictEqual(await result, undefined);

    finish = state.start();
    const token = { isCancellationRequested: false };
    result = state.providers.provideDefinition(DOCUMENT, POSITION, token);
    token.isCancellationRequested = true;
    finish(state.newClient());
    assert.strictEqual(await result, undefined);
    assert.deepStrictEqual(state.requests, []);
});
