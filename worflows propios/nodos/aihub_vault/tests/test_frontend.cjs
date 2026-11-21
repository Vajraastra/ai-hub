const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");
const PICKER_SOURCE = fs.readFileSync(path.join(__dirname, "../web/vault_picker.js"), "utf8");
const STACK_SOURCE = fs.readFileSync(path.join(__dirname, "../web/vault_stack.js"), "utf8");
const HASH_A = "a".repeat(64);
const HASH_B = "b".repeat(64);
const SESSION = "12345678-1234-1234-1234-123456789abc";
const VAULT_URL = "http://127.0.0.1:9753/vault";
const VAULT_ORIGIN = "http://127.0.0.1:9753";

class Element {
    constructor(tag, document) {
        this.tagName = tag; this.ownerDocument = document; this.style = {}; this.children = [];
        this.listeners = new Map(); this.attributes = {}; this.value = ""; this.open = false;
        if (tag === "iframe") this.contentWindow = { messages: [], postMessage(value, origin) { this.messages.push({ value, origin }); } };
    }
    append(...items) { for (const item of items) { item.parentNode = this; this.children.push(item); } }
    replaceChildren(...items) { this.children.forEach((item) => { item.parentNode = null; }); this.children = []; this.append(...items); }
    addEventListener(type, callback) { if (!this.listeners.has(type)) this.listeners.set(type, new Set()); this.listeners.get(type).add(callback); }
    removeEventListener(type, callback) { this.listeners.get(type)?.delete(callback); }
    dispatch(type, event = {}) { for (const callback of [...(this.listeners.get(type) || [])]) callback(event); }
    setAttribute(key, value) { this.attributes[key] = value; }
    setCustomValidity(value) { this.validity = value; }
    focus() { this.ownerDocument.activeElement = this; }
    showModal() { this.open = true; }
    close() { this.open = false; this.dispatch("close"); }
    remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((item) => item !== this); this.parentNode = null; }
}

function elements(root, tag, result = []) {
    if (root?.tagName === tag) result.push(root);
    for (const child of root?.children || []) elements(child, tag, result);
    return result;
}
function event(data = {}) { return { preventDefault() {}, stopPropagation() {}, ...data }; }
function detail(hash, file = "Anima/style.safetensors") {
    return { hash, backend_file: file, name: "LoRA " + hash.slice(0, 4), model_type: "lora", base_model: "Anima" };
}
function response(data, ok = true) { return { ok, json: async () => data }; }
function deferred() { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; }
async function until(predicate) { for (let i = 0; i < 40; i++) { if (predicate()) return; await Promise.resolve(); } throw new Error("Expected state did not settle"); }

function harness({ configUrl = VAULT_URL, fetchApi, rows = [], widgetCallbackTiming } = {}) {
    const document = { activeElement: null };
    document.createElement = (tag) => new Element(tag, document);
    document.createTextNode = (text) => Object.assign(new Element("#text", document), { textContent: text });
    document.body = new Element("body", document);
    let nonce = 0;
    const window = new Element("window", document);
    window.location = { origin: "http://127.0.0.1:8189" };
    window.crypto = { randomUUID: () => SESSION.slice(0, -1) + String(nonce++) };
    window.open = () => { throw new Error("The picker must not open another tab"); };
    const frames = [];
    const requests = [];
    let extension;
    const sandbox = {
        document, window, AbortController, URL, setTimeout, clearTimeout, console,
        requestAnimationFrame: (callback) => frames.push(callback),
        app: { registerExtension(value) { extension = value; } },
        api: { fetchApi(url, options) {
            requests.push({ url, options });
            if (fetchApi) return fetchApi(url, options);
            if (url === "/aihub-vault/config") return Promise.resolve(response({ vault_url: configUrl }));
            const hash = url.split("/").pop();
            return Promise.resolve(response(detail(hash)));
        } },
    };
    const strip = (source) => source.replace(/^import .*$/gm, "").replace(/\bexport /g, "");
    vm.runInNewContext(strip(PICKER_SOURCE) + "\n" + strip(STACK_SOURCE) +
        "\nglobalThis.helpers={validateVaultUrl,buildPickerUrl,readPickerSelection,createSelectionReceiver,openVaultPicker,normalizeStack};", sandbox);
    class Node {
        constructor(raw) {
            const widget = { name: "stack_data", inputEl: { style: {} } };
            let value = raw;
            Object.defineProperty(widget, "value", {
                get: () => value,
                set(next) {
                    value = next;
                    const notify = () => widget.callback?.(widget.value);
                    // Match ComfyUI DOMWidgetImpl's value setter callback.
                    if (widgetCallbackTiming === "synchronous") notify();
                    else if (widgetCallbackTiming === "deferred") Promise.resolve().then(notify);
                },
            });
            this.widgets = [widget]; this.size = [470, 200]; this.graph = { change() {} };
        }
        addDOMWidget(name, type, element, options) { const widget = { name, type, element, options }; this.widgets.push(widget); return widget; }
        computeSize() { return [470, 120 + (this.widgets.find((widget) => widget.name === "vault_cards")?.computeSize()[1] || 0)]; }
        setSize(size) { this.onResize?.(size); this.size = size; }
        setDirtyCanvas() {}
    }
    extension.beforeRegisterNodeDef(Node, { name: "AIHubVaultLoraStack" });
    const make = (raw = JSON.stringify({ version: 1, loras: rows })) => { const node = new Node(raw); node.onNodeCreated(); return node; };
    const node = make();
    const root = node.widgets.find((widget) => widget.name === "vault_cards").element;
    const addButton = elements(root, "button").find((button) => button.textContent === "Agregar LoRA");
    const open = async (target = node) => {
        const ui = target.widgets.find((widget) => widget.name === "vault_cards").element;
        elements(ui, "button").find((button) => button.textContent === "Agregar LoRA").dispatch("click", event());
        await until(() => target.__aihubVault.picker || !target.__aihubVault.pickerOpening);
        return elements(document.body, "iframe")[0];
    };
    const send = (frame, hash, overrides = {}) => {
        const sessionId = new URL(frame.src).searchParams.get("picker_session");
        window.dispatch("message", { origin: VAULT_ORIGIN, source: frame.contentWindow,
            data: { type: "aihub-vault:select-lora", sessionId, hash }, ...overrides });
    };
    return { ...sandbox.helpers, document, window, requests, node, make, root, addButton, open, send, frames };
}

test("picker URL is restricted to the fixed local Vault and binds nonce and parent origin", () => {
    const h = harness();
    assert.equal(h.validateVaultUrl(VAULT_URL).origin, VAULT_ORIGIN);
    for (const url of ["https://example.com/vault", "http://127.0.0.1:9999/vault", "http://localhost:9753/vault", VAULT_URL + "?url=x", "http://x:y@127.0.0.1:9753/vault", VAULT_URL + "/else", "javascript:alert(1)"]) {
        assert.throws(() => h.validateVaultUrl(url));
    }
    const url = h.buildPickerUrl(VAULT_URL, h.window.location.origin, SESSION);
    assert.equal(url.searchParams.get("picker"), "loras");
    assert.equal(url.searchParams.get("picker_session"), SESSION);
    assert.equal(url.searchParams.get("target_origin"), h.window.location.origin);
    assert.throws(() => h.buildPickerUrl(VAULT_URL, "https://example.com", SESSION));
    assert.throws(() => h.buildPickerUrl(VAULT_URL, h.window.location.origin, "short"));
});

test("selection rejects wrong origin, iframe, nonce, message type and malformed hash", () => {
    const h = harness();
    const source = {};
    const expected = { origin: VAULT_ORIGIN, source, sessionId: SESSION };
    const valid = { origin: VAULT_ORIGIN, source, data: { type: "aihub-vault:select-lora", sessionId: SESSION, hash: HASH_A.toUpperCase() } };
    assert.equal(h.readPickerSelection(valid, expected), HASH_A);
    for (const invalid of [
        { ...valid, origin: "http://localhost:9753" }, { ...valid, source: {} },
        { ...valid, data: { ...valid.data, sessionId: "another-session-123456" } },
        { ...valid, data: { ...valid.data, hash: "../file" } }, { ...valid, data: { ...valid.data, type: "select" } },
        { ...valid, data: null },
    ]) assert.equal(h.readPickerSelection(invalid, expected), null);
});

test("receiver serializes concurrent selections and sends status acknowledgments to exact origin", async () => {
    const h = harness(); const source = {}; const seen = new Set(); const replies = []; let running = 0; let maxRunning = 0;
    const receiver = h.createSelectionReceiver({ origin: VAULT_ORIGIN, source: () => source, sessionId: SESSION,
        async onSelect(hash) { running++; maxRunning = Math.max(maxRunning, running); await Promise.resolve();
            const status = seen.has(hash) ? "exists" : "added"; seen.add(hash); running--; return { status, message: status }; },
        sendResult: (value, origin) => replies.push({ value, origin }) });
    const send = (hash) => receiver.handleMessage({ origin: VAULT_ORIGIN, source, data: { type: "aihub-vault:select-lora", sessionId: SESSION, hash } });
    send(HASH_A); send(HASH_A); send(HASH_B); await receiver.pending();
    assert.equal(maxRunning, 1);
    assert.deepEqual(replies.map((reply) => reply.value.status), ["added", "exists", "added"]);
    assert.ok(replies.every((reply) => reply.origin === VAULT_ORIGIN && reply.value.sessionId === SESSION));
    receiver.close();
});

test("receiver reports a failure and continues with the next selection", async () => {
    const h = harness(); const source = {}; const replies = [];
    const receiver = h.createSelectionReceiver({ origin: VAULT_ORIGIN, source: () => source, sessionId: SESSION,
        async onSelect(hash) { if (hash === HASH_A) throw new Error("Hub unavailable"); return { status: "added", message: "Ready" }; },
        sendResult: (value) => replies.push(value) });
    for (const hash of [HASH_A, HASH_B]) receiver.handleMessage({ origin: VAULT_ORIGIN, source, data: { type: "aihub-vault:select-lora", sessionId: SESSION, hash } });
    await receiver.pending();
    assert.deepEqual(replies.map((reply) => reply.status), ["error", "added"]);
    assert.equal(replies[0].message, "Hub unavailable"); receiver.close();
});

test("closing receiver aborts in-flight work, skips queued selections and sends no late ACK", async () => {
    const h = harness(); const source = {}; const waiting = deferred(); const replies = []; let signal; let calls = 0;
    const receiver = h.createSelectionReceiver({ origin: VAULT_ORIGIN, source: () => source, sessionId: SESSION,
        async onSelect(hash, options) { calls++; signal = options.signal; await waiting.promise; return { status: "added" }; },
        sendResult: (value) => replies.push(value) });
    for (const hash of [HASH_A, HASH_B]) receiver.handleMessage({ origin: VAULT_ORIGIN, source, data: { type: "aihub-vault:select-lora", sessionId: SESSION, hash } });
    await until(() => signal); receiver.close(); waiting.resolve(); await receiver.pending();
    assert.equal(signal.aborted, true); assert.equal(calls, 1); assert.equal(replies.length, 0);
});

test("modal embeds the actual Vault in a viewport dialog and removes iframe and listener on close", () => {
    const h = harness(); let closed = 0;
    const picker = h.openVaultPicker({ vaultUrl: VAULT_URL, onSelect: async () => ({ status: "added" }), onClose: () => closed++,
        windowObject: h.window, documentObject: h.document });
    const dialog = elements(h.document.body, "dialog")[0]; const frame = elements(dialog, "iframe")[0];
    assert.equal(dialog.style.width, "90vw"); assert.equal(dialog.style.height, "90vh"); assert.equal(dialog.open, true);
    assert.equal(new URL(frame.src).pathname, "/vault"); assert.equal(frame.attributes.sandbox, "allow-scripts allow-same-origin");
    assert.equal(h.window.listeners.get("message").size, 1);
    picker.close(); picker.close();
    assert.equal(frame.src, "about:blank"); assert.equal(elements(h.document.body, "iframe").length, 0);
    assert.equal(h.window.listeners.get("message").size, 0); assert.equal(closed, 1);
});

test("Escape closes modal and removes its message receiver", () => {
    const h = harness(); h.openVaultPicker({ vaultUrl: VAULT_URL, onSelect: async () => ({ status: "added" }), windowObject: h.window, documentObject: h.document });
    elements(h.document.body, "dialog")[0].dispatch("cancel", event());
    assert.equal(elements(h.document.body, "dialog").length, 0); assert.equal(h.window.listeners.get("message").size, 0);
});

test("Agregar LoRA uses only real Vault iframe, adds selections and preserves disabled zero-weight rows", async () => {
    const saved = { hash: HASH_B, backend_file: "Anima/original.safetensors", enabled: false, strength_model: 0, strength_clip: 0 };
    const h = harness({ rows: [saved] }); const frame = await h.open();
    assert.ok(frame); assert.equal(h.requests.length, 1); assert.equal(h.requests[0].url, "/aihub-vault/config");
    h.send(frame, HASH_A); await h.node.__aihubVault.picker.pending();
    const rows = JSON.parse(h.node.widgets[0].value).loras;
    assert.equal(rows.length, 2); assert.equal(rows[0].enabled, false); assert.equal(rows[0].strength_model, 0); assert.equal(rows[0].strength_clip, 0);
    assert.equal(rows[1].hash, HASH_A); assert.equal(rows[1].strength_model, 1);
    assert.equal(frame.contentWindow.messages[0].value.status, "added"); assert.equal(h.node.__aihubVault.picker.closed, false);
    h.send(frame, HASH_B); await h.node.__aihubVault.picker.pending();
    assert.equal(frame.contentWindow.messages[1].value.status, "exists"); assert.equal(JSON.parse(h.node.widgets[0].value).loras[0].enabled, false);
    assert.ok(h.requests.every((request) => request.url === "/aihub-vault/config" || /^\/aihub-vault\/models\/[a-f0-9]{64}$/.test(request.url)));
    assert.equal(typeof h.node.onDragDrop, "undefined"); h.node.onRemoved();
});

test("rapid duplicate messages are idempotent and path comparison normalizes Windows separators and case", async () => {
    const h = harness({ rows: [{ backend_file: "ANIMA\\STYLE.SAFETENSORS", enabled: false, strength_model: 0 }] });
    const frame = await h.open(); h.send(frame, HASH_A); h.send(frame, HASH_A); await h.node.__aihubVault.picker.pending();
    assert.equal(JSON.parse(h.node.widgets[0].value).loras.length, 1);
    assert.equal(JSON.parse(h.node.widgets[0].value).loras[0].strength_model, 0);
    assert.deepEqual(frame.contentWindow.messages.map((item) => item.value.status), ["exists", "exists"]);
    h.node.onRemoved();
});

test("node removal cancels metadata fetch and a late response cannot mutate the saved stack", async () => {
    const waiting = deferred(); let metadataSignal;
    const h = harness({ fetchApi(url, options) {
        if (url.endsWith("/config")) return Promise.resolve(response({ vault_url: VAULT_URL }));
        metadataSignal = options.signal; return waiting.promise;
    } });
    const frame = await h.open(); const picker = h.node.__aihubVault.picker; const original = h.node.widgets[0].value;
    h.send(frame, HASH_A); await until(() => metadataSignal);
    h.node.onRemoved(); assert.equal(metadataSignal.aborted, true);
    waiting.resolve(response(detail(HASH_A))); await picker.pending();
    assert.equal(h.node.widgets[0].value, original); assert.equal(elements(h.document.body, "iframe").length, 0);
    assert.equal(h.window.listeners.get("message").size, 0); assert.equal(frame.contentWindow.messages.length, 0);
});

test("invalid saved JSON blocks picker opening without discarding the original content", async () => {
    const h = harness(); const node = h.make("{bad json"); await h.open(node);
    assert.equal(node.widgets[0].value, "{bad json"); assert.equal(h.requests.length, 0); assert.equal(elements(h.document.body, "dialog").length, 0);
});

test("restoring a workflow closes the old picker and restores zero weights and disabled state", async () => {
    const h = harness(); await h.open();
    h.node.widgets[0].value = JSON.stringify({ version: 1, loras: [{ hash: HASH_B, enabled: false, strength_model: 0, strength_clip: 0 }] });
    h.node.onConfigure(); assert.equal(elements(h.document.body, "dialog").length, 0);
    assert.equal(h.window.listeners.get("message").size, 0); assert.equal(h.node.__aihubVault.rows[0].enabled, false);
    const clone = h.make(h.node.widgets[0].value); assert.equal(clone.__aihubVault.rows[0].strength_model, 0);
    assert.equal(clone.widgets.filter((widget) => widget.name === "vault_cards").length, 1);
});

test("unexpected config URL is rejected before an iframe is created", async () => {
    const h = harness({ configUrl: "https://attacker.example/vault" }); await h.open();
    assert.equal(elements(h.document.body, "iframe").length, 0);
    assert.ok(elements(h.root, "div").some((element) => String(element.textContent).includes("solo puede abrir")));
});

test("dialog creation failure keeps its original error and cleans up the partial modal", async () => {
    const h = harness();
    const create = h.document.createElement;
    h.document.createElement = (tag) => {
        const element = create(tag);
        if (tag === "dialog") element.showModal = () => { throw new Error("dialog failed to open"); };
        return element;
    };
    await h.open();
    assert.equal(elements(h.document.body, "dialog").length, 0);
    assert.equal(h.window.listeners.get("message").size, 0);
    assert.ok(elements(h.root, "div").some((element) => element.textContent === "dialog failed to open"));
});

for (const timing of ["synchronous", "deferred"]) {
    test(`Comfy DOMWidget setter callback keeps picker open after internal writes (${timing})`, async () => {
        const h = harness({ widgetCallbackTiming: timing, fetchApi(url) {
            if (url.endsWith("/config")) return Promise.resolve(response({ vault_url: VAULT_URL }));
            const hash = url.split("/").pop();
            return Promise.resolve(response(detail(hash, `Anima/${hash.slice(0, 4)}.safetensors`)));
        } });
        const frame = await h.open();
        const picker = h.node.__aihubVault.picker;
        h.send(frame, HASH_A); await picker.pending(); await Promise.resolve();
        assert.equal(picker.closed, false, "the picker must remain after its own DOMWidget value setter invokes callback");
        assert.equal(h.node.__aihubVault.picker, picker);
        assert.equal(elements(h.document.body, "iframe")[0], frame);
        h.send(frame, HASH_B); await picker.pending(); await Promise.resolve();
        assert.equal(JSON.parse(h.node.widgets[0].value).loras.length, 2);
        assert.deepEqual(frame.contentWindow.messages.map((item) => item.value.status), ["added", "added"]);
        assert.equal(picker.closed, false);
        h.node.onRemoved();
    });
}

test("external onConfigure still closes the picker even when the saved JSON is identical", async () => {
    const h = harness({ widgetCallbackTiming: "synchronous" }); const frame = await h.open();
    const picker = h.node.__aihubVault.picker;
    h.send(frame, HASH_A); await picker.pending();
    assert.equal(picker.closed, false);
    const saved = h.node.widgets[0].value;
    h.node.onConfigure({ widgets_values: [saved] });
    assert.equal(h.node.widgets[0].value, saved);
    assert.equal(picker.closed, true);
    assert.equal(elements(h.document.body, "iframe").length, 0);
    assert.equal(h.window.listeners.get("message").size, 0);
});

test("external JSON edits still restore rows and invalidate an open picker", async () => {
    const h = harness({ widgetCallbackTiming: "synchronous" }); await h.open();
    const picker = h.node.__aihubVault.picker;
    h.node.widgets[0].value = JSON.stringify({ version: 1, loras: [{ hash: HASH_B, enabled: false, strength_model: 0 }] });
    assert.equal(picker.closed, true);
    assert.equal(h.node.__aihubVault.rows[0].hash, HASH_B);
    assert.equal(h.node.__aihubVault.rows[0].enabled, false);
    assert.equal(h.node.__aihubVault.rows[0].strength_model, 0);
});