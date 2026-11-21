const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");
const source = fs.readFileSync(path.join(__dirname, "../web/image_prompt.js"), "utf8");
const VISION = "qwen3vl_8b_fp8_scaled.safetensors";
const flush = async () => { for (let i = 0; i < 24; i++) await Promise.resolve(); };
const deferred = () => { let resolve, reject; const promise = new Promise((yes, no) => { resolve = yes; reject = no; }); return { promise, resolve, reject }; };
const response = (body, status = 200) => ({ ok: status >= 200 && status < 300, status, json: async () => body });
const history = (kind, text = "visible illustration", extra = {}) => ({ job: {
  status: { completed: true, status_str: "success", messages: [["execution_cached", { nodes: ["analysis"] }]] },
  outputs: { analysis: kind === "tags" ? { text: [text] } : { pixaroma_ai_prompt: [{ text, generated: true, ...extra }] } },
} });
function paint(id = 4, file = "pixaroma/composite.png") {
  return { id, title: `Image ${id}`, comfyClass: "PixaromaPaint", widgets: [{ name: "PaintWidget", value: { paint_json: JSON.stringify({ composite_path: file }) } }] };
}
function harness({ handler, properties = {}, text = "reviewed saved text", extraNodes = [], wrapConstructor = true } = {}) {
  let extension, nextTimer = 0;
  const timers = new Map(), calls = [], controllers = [];
  class TrackedController extends AbortController {
    constructor() {
      super(); this.listeners = new Set(); controllers.push(this);
      const add = this.signal.addEventListener.bind(this.signal), remove = this.signal.removeEventListener.bind(this.signal);
      this.signal.addEventListener = (type, callback, options) => { if (type === "abort") this.listeners.add(callback); return add(type, callback, options); };
      this.signal.removeEventListener = (type, callback, options) => { if (type === "abort") this.listeners.delete(callback); return remove(type, callback, options); };
    }
  }
  const app = { registerExtension(value) { extension = value; } };
  const api = { async fetchApi(url, options = {}) { calls.push({ url, options }); return handler ? handler(url, options, calls.length) : response({}); } };
  const context = { app, api, AbortController: TrackedController, Date,
    setTimeout(callback, ms) { const id = ++nextTimer; timers.set(id, { callback, ms }); return id; },
    clearTimeout(id) { timers.delete(id); },
    document: { createElement() { return { style: {}, textContent: "" }; } },
  };
  vm.runInNewContext(source.replace(/^import .*$/gm, "").replace(/^export /gm, "") + "\nglobalThis.helpers = { savedPaintSource, analysisPrompt, analysisText, applyToPrompt };", context);
  class Node {
    constructor() {
      this.id = 30; this.comfyClass = "AIHubImagePrompt"; this.properties = { ...properties };
      this.widgets = [{ name: "text", value: text, callback: () => this.hooks.text++ }];
      this.hooks = { created: 0, configured: 0, removed: 0, before: 0, after: 0, change: 0, dirty: 0, text: 0, positive: 0, negative: 0 };
      this.nodes = new Map([paint(), paint(25), ...extraNodes].map(item => [String(item.id), item]));
      this.nodes.set("5", { id: 5, comfyClass: "CLIPTextEncode", inputs: [], widgets: [{ name: "text", value: "original positive", callback: () => this.hooks.positive++ }] });
      this.nodes.set("6", { id: 6, comfyClass: "CLIPTextEncode", inputs: [], widgets: [{ name: "text", value: "original negative", callback: () => this.hooks.negative++ }] });
      this.nodes.set("30", this);
      this.graph = { _nodes: [...this.nodes.values()], getNodeById: id => this.nodes.get(String(id)),
        beforeChange: () => this.hooks.before++, afterChange: () => this.hooks.after++, change: () => this.hooks.change++, setDirtyCanvas: () => this.hooks.dirty++,
      };
    }
    onNodeCreated() { this.hooks.created++; }
    onConfigure() { this.hooks.configured++; }
    onRemoved() { this.hooks.removed++; }
    addWidget(type, name, value, callback, options) { const widget = { type, name, value, callback, options }; this.widgets.push(widget); return widget; }
    addDOMWidget(name, type, element, options) { const widget = { name, type, element, options }; this.widgets.push(widget); return widget; }
  }
  if (wrapConstructor) extension.beforeRegisterNodeDef(Node, { name: "AIHubImagePrompt" });
  const node = new Node(); node.size = [330, 100]; node.computeSize = () => [330, 80 + node.widgets.length * 28]; node.setSize = size => { node.size = size; }; app.graph = node.graph; node.onNodeCreated();
  const widget = name => node.widgets.find(item => item.name === name);
  const click = name => widget(name).callback();
  const tick = async ms => { for (const [id, timer] of [...timers]) if (timer.ms === ms) { timers.delete(id); timer.callback(); } await flush(); };
  return { node, Node, extension, calls, timers, controllers, helpers: context.helpers, widget, click, tick,
    text: () => widget("text").value, positive: () => node.nodes.get("5").widgets[0].value, negative: () => node.nodes.get("6").widgets[0].value,
    status: () => node.__aihubImagePrompt.status.textContent,
  };
}

test("saved Paint object and string states yield only the persisted composite path", () => {
  const h = harness(); assert.equal(h.helpers.savedPaintSource(h.node.graph, 4), "pixaroma/composite.png");
  h.node.nodes.get("4").widgets[0].value = JSON.stringify({ composite_path: "pixaroma\\saved.png" });
  assert.equal(h.helpers.savedPaintSource(h.node.graph, "4"), "pixaroma/saved.png");
});

test("missing/wrong source and absent, malformed or nonobject Paint state fail before analysis", () => {
  const h = harness(); const saved = h.helpers.savedPaintSource;
  assert.throws(() => saved(h.node.graph, 999), /editor/); assert.throws(() => saved(h.node.graph, 5), /editor/);
  for (const value of [null, undefined, {}, { paint_json: "{" }, { paint_json: "null" }, { paint_json: "[]" }, { paint_json: "{}" }]) {
    h.node.nodes.get("4").widgets[0].value = value; assert.throws(() => saved(h.node.graph, 4));
  }
});

test("paths reject traversal, absolute paths, drives, streams, controls and empty components", () => {
  const h = harness();
  for (const value of ["../outside.png", "pixaroma/../outside.png", "pixaroma/./x.png", "/a.png", "\\\\server\\x.png", "C:\\a.png", "x.png:stream", "x\0.png", "x\n.png", "a//b.png", "a/", "", "a".repeat(2049)]) {
    assert.throws(() => h.helpers.analysisPrompt(value, "tags"), undefined, JSON.stringify(value));
    h.node.nodes.get("4").widgets[0].value = { paint_json: JSON.stringify({ composite_path: value }) };
    assert.throws(() => h.helpers.savedPaintSource(h.node.graph, 4), undefined, JSON.stringify(value));
  }
});

test("WD request contains exactly image and tagger with the real threshold contract", () => {
  const { helpers } = harness(); const graph = helpers.analysisPrompt("pixaroma/a.png", "tags");
  assert.deepEqual(Object.keys(graph).sort(), ["analysis", "image"]);
  assert.equal(graph.image.class_type, "LoadImage"); assert.equal(graph.image.inputs.image, "pixaroma/a.png");
  assert.equal(graph.analysis.class_type, "AIHubWDTaggerTask");
  assert.deepEqual(JSON.parse(JSON.stringify(graph.analysis.inputs)), { image: ["image", 0], general_threshold: .35, character_threshold: .85, include_characters: false, include_rating: false });
});

test("LLM request contains exactly image and Pixaroma with actual AIPromptState and existing Qwen model", () => {
  const { helpers } = harness(); const graph = helpers.analysisPrompt("pixaroma/a.png", "caption");
  assert.equal(Object.keys(graph).length, 2); assert.equal(graph.analysis.class_type, "PixaromaAIPrompt");
  assert.equal(graph.analysis.inputs.PixAIPromptState, undefined);
  const state = JSON.parse(graph.analysis.inputs.AIPromptState);
  assert.equal(state.model, VISION); assert.equal(state.clip_type, "minimax"); assert.equal(state.max_length, 384);
  assert.equal(state.seed, 0); assert.equal(state.do_sample, false); assert.equal(state.thinking, false); assert.equal(state.release_model, true);
  assert.equal(state.mtp, false); assert.equal(state.use_default_template, true); assert.equal(state.formula, "");
  assert.match(state.idea, /visible image/); assert.match(state.idea, /\/no_think$/);
  assert.throws(() => helpers.analysisPrompt("a.png", "unknown"), /reconocido/);
});

test("history handles absent/incomplete runs and successful cached results for both tasks", () => {
  const { analysisText } = harness().helpers;
  assert.equal(analysisText({}, "job", "tags"), null);
  assert.equal(analysisText({ job: { status: { completed: false } } }, "job", "caption"), null);
  assert.equal(analysisText(history("tags", "  blue hair, apron  "), "job", "tags"), "blue hair, apron");
  assert.equal(analysisText(history("caption", "  A visible figure.  "), "job", "caption"), "A visible figure.");
});

test("history exposes execution errors, interruptions and invalid completion without inventing output", () => {
  const { analysisText } = harness().helpers;
  for (const kind of ["tags", "caption"]) {
    assert.throws(() => analysisText({ job: { status: { messages: [["execution_error", { exception_message: "missing model" }]] } } }, "job", kind), /missing model/);
    assert.throws(() => analysisText({ job: { status: { messages: [["execution_interrupted", {}]] } } }, "job", kind), /falló/);
    assert.throws(() => analysisText({ job: { status: { status_str: "error", messages: {} } } }, "job", kind), /falló/);
    assert.throws(() => analysisText({ job: { status: { completed: true, status_str: "pending" } } }, "job", kind), /confirmó/);
  }
});

test("history rejects empty/malformed results and Pixaroma pass-through when generation failed", () => {
  const { analysisText } = harness().helpers;
  for (const kind of ["tags", "caption"]) {
    for (const text of ["", "  ", null, 7]) assert.throws(() => analysisText(history(kind, text), "job", kind), /texto utilizable/);
    assert.throws(() => analysisText({ job: { status: { completed: true }, outputs: { analysis: { text: "not a list", pixaroma_ai_prompt: {} } } } }, "job", kind), /texto utilizable/);
  }
  assert.throws(() => analysisText(history("caption", "instruction echoed", { generated: false }), "job", "caption"), /no generó/);
  assert.throws(() => analysisText({}, "job", "other"), /reconocido/);
});

test("manual apply copies editable text only to positive 5, preserves negative and calls its widget", () => {
  const h = harness(); h.helpers.applyToPrompt(h.node, "  edited positive  ");
  assert.equal(h.positive(), "edited positive"); assert.equal(h.negative(), "original negative");
  assert.equal(h.text(), "reviewed saved text"); assert.equal(h.node.hooks.positive, 1); assert.equal(h.node.hooks.negative, 0);
  assert.equal(h.node.hooks.before, 1); assert.equal(h.node.hooks.after, 1);
});

test("apply rejects other destination, linked text, absent target/widget, wrong type and blank text", () => {
  const h = harness(); const apply = () => h.helpers.applyToPrompt(h.node, "result");
  h.node.properties.aihub_target_prompt_node = 6; assert.throws(apply, /positivo 5/); assert.equal(h.negative(), "original negative");
  h.node.properties.aihub_target_prompt_node = 5;
  const target = h.node.nodes.get("5"); target.inputs = [{ name: "text", link: 3 }]; assert.throws(apply, /cable/);
  target.inputs = []; target.comfyClass = "SomeOtherNode"; assert.throws(apply, /encontró/);
  target.comfyClass = "CLIPTextEncode"; const widgets = target.widgets; target.widgets = []; assert.throws(apply, /encontró/); target.widgets = widgets;
  h.node.nodes.delete("5"); assert.throws(apply, /encontró/); h.node.nodes.set("5", target);
  assert.throws(() => h.helpers.applyToPrompt(h.node, "  "), /Primero/); assert.equal(h.positive(), "original positive");
});

test("creation/load/configuration never request work, duplicate controls or overwrite persistent text/properties", () => {
  const h = harness({ properties: { aihub_source_image_node: 25, aihub_caption_model: VISION } });
  const count = h.node.widgets.length;
  for (let i = 0; i < 8; i++) { h.node.onNodeCreated(); h.node.onConfigure(); h.extension.loadedGraphNode(h.node); }
  assert.equal(h.calls.length, 0); assert.equal(h.node.widgets.length, count);
  assert.equal(h.widget("Imagen a analizar").value, "25 · Image 25"); assert.equal(h.text(), "reviewed saved text");
  assert.equal(h.node.properties.aihub_source_image_node, 25); assert.equal(h.node.properties.aihub_caption_model, VISION);
  assert.deepEqual(h.node.widgets.filter(widget => widget.serialize !== false).map(widget => widget.name), ["text"]);
  assert.equal(h.timers.size, 0);
});

test("source selection persists to properties and missing source is displayed honestly", () => {
  const h = harness({ properties: { aihub_source_image_node: 999 } });
  assert.equal(h.widget("Imagen a analizar").value, "Editor elegido no disponible"); assert.equal(h.node.properties.aihub_source_image_node, 999);
  h.widget("Imagen a analizar").callback("25 · Image 25"); assert.equal(h.node.properties.aihub_source_image_node, 25);
  assert.equal(h.node.hooks.change, 1); assert.equal(h.calls.length, 0);
  h.widget("Imagen a analizar").callback("6 · Forged"); assert.equal(h.node.properties.aihub_source_image_node, 25);
  assert.equal(h.widget("Imagen a analizar").value, "25 · Image 25");
});

test("describing writes only the assistant text; edited result reaches positive only by manual apply", async () => {
  const h = harness({ handler: url => response(url === "/prompt" ? { prompt_id: "job" } : history("caption", "A painted adult figure.")) });
  await h.click("Describir imagen (LLM)");
  assert.equal(h.calls.length, 2); const request = JSON.parse(h.calls[0].options.body);
  assert.equal(Object.keys(request.prompt).length, 2); assert.equal(request.extra_data.aihub_analysis, "caption");
  assert.equal(h.text(), "A painted adult figure."); assert.equal(h.positive(), "original positive"); assert.equal(h.negative(), "original negative");
  assert.equal(h.node.hooks.text, 1); assert.equal(h.node.hooks.positive, 0); assert.match(h.status(), /Listo/);
  h.widget("text").value = "Manually revised result"; h.click("Usar en prompt positivo");
  assert.equal(h.positive(), "Manually revised result"); assert.equal(h.negative(), "original negative"); assert.equal(h.calls.length, 2);
  assert.equal(h.timers.size, 0); assert.equal(h.node.__aihubImagePrompt.busy, false);
});

test("WD task uses its own history output, supports cache and retains source/model properties", async () => {
  const h = harness({ properties: { aihub_source_image_node: 25 }, handler: url => response(url === "/prompt" ? { prompt_id: "job" } : history("tags", "apron, illustration")) });
  await h.click("Obtener etiquetas (WD)"); assert.equal(h.text(), "apron, illustration"); assert.equal(h.positive(), "original positive");
  const request = JSON.parse(h.calls[0].options.body); assert.equal(request.prompt.image.inputs.image, "pixaroma/composite.png");
  assert.equal(request.prompt.analysis.class_type, "AIHubWDTaggerTask"); assert.equal(h.node.properties.aihub_source_image_node, 25);
  assert.equal(h.node.properties.aihub_caption_model, VISION); assert.equal(h.timers.size, 0);
});

test("unsaved image fails without enqueueing or changing text", async () => {
  const h = harness(); h.node.nodes.get("4").widgets[0].value = { paint_json: "{}" };
  await h.click("Describir imagen (LLM)"); assert.equal(h.calls.length, 0); assert.equal(h.text(), "reviewed saved text");
  assert.match(h.status(), /Save/); assert.equal(h.timers.size, 0);
});

test("invalid HTTP/JSON and rejected queue responses do not poll or overwrite previous text", async () => {
  const badReplies = [response({ error: { message: "missing image" } }, 400), response({}), response({ prompt_id: "job", node_errors: { analysis: { errors: [] } } }), response(null), { ok: true, status: 200, json: async () => { throw Error("bad JSON"); } }];
  for (const reply of badReplies) {
    const h = harness({ handler: () => reply }); await h.click("Obtener etiquetas (WD)");
    assert.equal(h.calls.length, 1); assert.equal(h.text(), "reviewed saved text"); assert.match(h.status(), /No se completó/);
    assert.equal(h.timers.size, 0); assert.equal(h.node.__aihubImagePrompt.busy, false);
  }
});

test("polling cleans abort listeners between waits and a second button never enqueues concurrently", async () => {
  let polls = 0;
  const h = harness({ handler: url => response(url === "/prompt" ? { prompt_id: "job" } : ++polls < 3 ? {} : history("tags", "cached tags")) });
  const pending = h.click("Obtener etiquetas (WD)"); await flush();
  assert.equal(h.calls.length, 2); assert.equal(h.controllers[0].listeners.size, 1);
  await h.click("Describir imagen (LLM)"); assert.equal(h.calls.length, 2);
  await h.tick(650); assert.equal(h.calls.length, 3); assert.equal(h.controllers[0].listeners.size, 1);
  await h.tick(650); await pending; assert.equal(h.calls.length, 4); assert.equal(h.controllers[0].listeners.size, 0);
  assert.equal(h.text(), "cached tags"); assert.equal(h.timers.size, 0);
});

test("network and temporary HTTP failures recover the accepted analysis without another POST", async () => {
  let polls = 0;
  const h = harness({ handler: url => {
    if (url === "/prompt") return response({ prompt_id: "job" });
    polls++;
    if (polls === 1) throw new TypeError("Failed to fetch");
    if (polls === 2) return response({ error: "Restarting" }, 503);
    return response(polls === 3 ? {} : history("tags", "original job result"));
  } });
  const pending = h.click("Obtener etiquetas (WD)"); await flush();
  assert.equal(polls, 1); assert.match(h.status(), /mismo análisis/);
  await h.tick(1000); assert.equal(polls, 2);
  await h.tick(2000); assert.equal(polls, 3); assert.match(h.status(), /Analizando/);
  await h.tick(650); await pending;
  assert.deepEqual(h.calls.map(call => call.url), ["/prompt", "/history/job", "/history/job", "/history/job", "/history/job"]);
  assert.equal(h.text(), "original job result"); assert.equal(h.timers.size, 0);
});

test("permanent history error reports the unknown result without retrying or queueing again", async () => {
  const h = harness({ handler: url => url === "/prompt" ? response({ prompt_id: "job" }) : response({ error: "Missing job" }, 404) });
  await h.click("Describir imagen (LLM)");
  assert.deepEqual(h.calls.map(call => call.url), ["/prompt", "/history/job"]);
  assert.match(h.status(), /Missing job.*confirmar el resultado/); assert.equal(h.timers.size, 0);
});

test("removing the node while retrying history cancels the pending retry", async () => {
  const h = harness({ handler: url => url === "/prompt" ? response({ prompt_id: "job" }) : response({}, 503) });
  const pending = h.click("Obtener etiquetas (WD)"); await flush();
  assert.equal(h.controllers[0].listeners.size, 1); h.node.onRemoved(); await pending;
  assert.equal(h.calls.length, 2); assert.equal(h.timers.size, 0); assert.equal(h.controllers[0].listeners.size, 0);
});

test("an analysis that finishes after a manual edit preserves the edit and shows the new result", async () => {
  const gate = deferred();
  const h = harness({ handler: url => url === "/prompt" ? response({ prompt_id: "job" }) : gate.promise });
  const pending = h.click("Describir imagen (LLM)"); await flush();
  h.widget("text").value = "manual draft";
  gate.resolve(response(history("caption", "generated caption"))); await pending;
  assert.equal(h.text(), "manual draft"); assert.match(h.status(), /Image 4:\s+generated caption/);
  assert.equal(h.node.hooks.text, 0); assert.equal(h.node.properties.aihub_result_source_node, undefined);
});

test("a result records its source and cannot be copied while another editor is selected", async () => {
  const h = harness({ handler: url => response(url === "/prompt" ? { prompt_id: "job" } : history("tags", "original source tags")) });
  await h.click("Obtener etiquetas (WD)");
  assert.equal(h.node.properties.aihub_result_source_node, 4); assert.match(h.status(), /Image 4/);
  h.widget("Imagen a analizar").callback("25 · Image 25");
  assert.match(h.status(), /corresponde a Image 4/);
  h.click("Usar en prompt positivo"); assert.equal(h.positive(), "original positive");
  const loaded = harness({ properties: h.node.properties, text: h.text() });
  assert.match(loaded.status(), /corresponde a Image 4/);
  loaded.click("Usar en prompt positivo"); assert.equal(loaded.positive(), "original positive");
  loaded.widget("Imagen a analizar").callback("4 · Image 4");
  loaded.click("Usar en prompt positivo"); assert.equal(loaded.positive(), "original source tags");
});

test("removal during pending POST aborts and discards late response without polling", async () => {
  const gate = deferred(); const h = harness({ handler: () => gate.promise });
  const pending = h.click("Describir imagen (LLM)"); await flush(); h.node.onRemoved();
  assert.equal(h.calls[0].options.signal.aborted, true); assert.equal(h.node.hooks.removed, 1);
  gate.resolve(response({ prompt_id: "job" })); await pending;
  assert.equal(h.calls.length, 1); assert.equal(h.text(), "reviewed saved text"); assert.equal(h.positive(), "original positive");
  await h.click("Obtener etiquetas (WD)"); assert.equal(h.calls.length, 1); assert.equal(h.timers.size, 0);
});

test("removal during history discards late successful text and clears listeners/timers", async () => {
  const gate = deferred(); const h = harness({ handler: url => url === "/prompt" ? response({ prompt_id: "job" }) : gate.promise });
  const pending = h.click("Obtener etiquetas (WD)"); await flush(); assert.equal(h.calls.length, 2); h.node.onRemoved();
  gate.resolve(response(history("tags", "stale removed result"))); await pending;
  assert.equal(h.calls[1].options.signal.aborted, true); assert.equal(h.text(), "reviewed saved text"); assert.equal(h.positive(), "original positive");
  assert.equal(h.timers.size, 0); assert.equal(h.controllers[0].listeners.size, 0);
});

test("reconfiguring even identical properties invalidates a pending result", async () => {
  const gate = deferred(); const h = harness({ handler: url => url === "/prompt" ? response({ prompt_id: "job" }) : gate.promise });
  const pending = h.click("Describir imagen (LLM)"); await flush(); h.node.onConfigure();
  gate.resolve(response(history("caption", "stale configured result"))); await pending;
  assert.equal(h.text(), "reviewed saved text"); assert.equal(h.positive(), "original positive"); assert.equal(h.calls[0].options.signal.aborted, true);
  assert.equal(h.timers.size, 0);
});

test("changing selected source cancels the old analysis and persists the new choice without enqueueing", async () => {
  const gate = deferred(); const h = harness({ handler: url => url === "/prompt" ? response({ prompt_id: "job" }) : gate.promise });
  const pending = h.click("Describir imagen (LLM)"); await flush(); h.widget("Imagen a analizar").callback("25 · Image 25");
  gate.resolve(response(history("caption", "stale source result"))); await pending;
  assert.equal(h.text(), "reviewed saved text"); assert.equal(h.node.properties.aihub_source_image_node, 25);
  assert.equal(h.calls.length, 2); assert.equal(h.calls[0].options.signal.aborted, true); assert.match(h.status(), /Cambiaste la fuente/);
  assert.equal(h.timers.size, 0);
});

test("global timeout covers the POST itself and discards a late accepted task", async () => {
  const gate = deferred(); const h = harness({ handler: () => gate.promise });
  const pending = h.click("Describir imagen (LLM)"); await flush(); await h.tick(600000);
  assert.equal(h.calls[0].options.signal.aborted, true); assert.match(h.status(), /agotó la espera/);
  gate.resolve(response({ prompt_id: "job" })); await pending;
  assert.equal(h.calls.length, 1); assert.equal(h.text(), "reviewed saved text"); assert.equal(h.timers.size, 0);
});

test("removal while waiting for the next poll wakes the wait immediately", async () => {
  const h = harness({ handler: url => response(url === "/prompt" ? { prompt_id: "job" } : {}) });
  const pending = h.click("Obtener etiquetas (WD)"); await flush(); assert.equal(h.controllers[0].listeners.size, 1);
  h.node.onRemoved(); await pending;
  assert.equal(h.calls.length, 2); assert.equal(h.controllers[0].listeners.size, 0); assert.equal(h.timers.size, 0);
});
test("nodeCreated attaches controls without a wrapped constructor and accepts the type fallback", () => {
  const h = harness({ wrapConstructor: false }); assert.equal(h.node.widgets.length, 1);
  h.node.type = "AIHubImagePrompt"; delete h.node.comfyClass; h.extension.nodeCreated(h.node);
  const count = h.node.widgets.length; assert.equal(count, 6); assert.ok(h.node.size[1] >= h.node.computeSize()[1]);
  for (let i = 0; i < 5; i++) { h.extension.nodeCreated(h.node); h.extension.loadedGraphNode(h.node); h.extension.afterConfigureGraph(); }
  assert.equal(h.node.widgets.length, count); assert.equal(h.calls.length, 0); assert.equal(h.text(), "reviewed saved text");
  assert.equal(h.widget("Imagen a analizar").value, "4 · Image 4");
});

test("loadedGraphNode repairs an existing node and saved short size without constructor hooks", () => {
  const h = harness({ wrapConstructor: false, properties: { aihub_source_image_node: 25 } });
  h.extension.loadedGraphNode(h.node); assert.equal(h.node.widgets.length, 6);
  const requiredHeight = h.node.computeSize()[1]; h.node.size = [500, 95]; h.extension.loadedGraphNode(h.node);
  assert.deepEqual(Array.from(h.node.size), [500, requiredHeight]); assert.equal(h.widget("Imagen a analizar").value, "25 · Image 25");
  assert.equal(h.node.properties.aihub_source_image_node, 25); assert.equal(h.text(), "reviewed saved text"); assert.equal(h.calls.length, 0);
  h.node.size = [500, 1000]; h.extension.loadedGraphNode(h.node); assert.deepEqual(h.node.size, [500, 1000]);
});

test("afterConfigureGraph initializes preexisting assistants only and preserves foreign nodes", () => {
  const h = harness({ wrapConstructor: false }); const sourceWidgets = h.node.nodes.get("4").widgets.length;
  h.extension.afterConfigureGraph(); assert.equal(h.node.widgets.length, 6); assert.equal(h.calls.length, 0);
  assert.equal(h.node.nodes.get("4").widgets.length, sourceWidgets); assert.equal(h.node.nodes.get("5").widgets.length, 1);
  assert.equal(h.node.nodes.get("4").__aihubImagePrompt, undefined);
  h.extension.afterConfigureGraph(); assert.equal(h.node.widgets.length, 6);
});