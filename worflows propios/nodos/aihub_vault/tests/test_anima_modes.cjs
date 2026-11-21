const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");
const source = fs.readFileSync(path.join(__dirname, "../web/anima_modes.js"), "utf8");
const MODES = ["txt2img", "img2img", "SnapRef", "img2img + SnapRef"];
const MAIN = ["txt2img", "img2img", "SnapRef"];
const PREVIOUS = ["img2img", "SnapRef"];
const ROUTES = { txt2img: [28], img2img: [4, 14, 15], SnapRef: [16, 18, 25, 26, 27] };
const COMMON = [1, 2, 3, 5, 6, 9, 10, 11, 13];

function harness() {
  let extension;
  const sharedOptions = [...MODES];
  const nodeData = { name: "AIHubAnimaMode", input: { required: { mode: [sharedOptions] } } };
  const app = { registerExtension(value) { extension = value; } };
  vm.runInNewContext(source.replace(/^import .*$/gm, ""), { app });
  class Node {
    constructor({ properties = {}, mode = "txt2img", denoise = 0.3, routesPresent = true } = {}) {
      this.id = 19; this.comfyClass = "AIHubAnimaMode"; this.properties = properties; this.callbackCalls = 0;
      const node = this;
      this.widgets = [
        { name: "mode", type: "combo", value: mode, options: { values: sharedOptions }, callback() { node.callbackCalls++; } },
        { name: "denoise_img2img", type: "number", value: denoise, options: {} },
      ];
      this.size = [330, 200]; this.hooks = { created: 0, configured: 0, added: 0, before: 0, after: 0, dirty: 0 };
      this.nodes = new Map(COMMON.map((id) => [String(id), { id, mode: 4 }]));
      if (routesPresent) for (const id of Object.values(ROUTES).flat()) this.nodes.set(String(id), { id, mode: 4 });
      this.nodes.set("19", this); this.mode = 0;
      this.graph = {
        _groups: [{ title: "03 · TXT2IMG · texto" }, { title: "04 · IMG2IMG · dibujo" }, { title: "05 · SNAPREF · referencias" }, { title: "Otra sección", color: "keep" }],
        getNodeById: (id) => this.nodes.get(String(id)),
        beforeChange: () => this.hooks.before++, afterChange: () => this.hooks.after++, setDirtyCanvas: () => this.hooks.dirty++,
      };
    }
    onNodeCreated() { this.hooks.created++; }
    onConfigure() { this.hooks.configured++; }
    onAdded() { this.hooks.added++; }
    addWidget(type, name, value, callback, options) { const widget = { type, name, value, callback, options }; this.widgets.push(widget); return widget; }
    computeSize() { return [330, 120 + this.widgets.length * 20]; }
    setSize(size) { this.size = size; }
  }
  extension.beforeRegisterNodeDef(Node, nodeData);
  const make = (options) => { const node = new Node(options); node.onNodeCreated(); return node; };
  return { extension, Node, make, sharedOptions, nodeData, app };
}
const mode = (node) => node.widgets.find((widget) => widget.name === "mode");
const denoise = (node) => node.widgets.find((widget) => widget.name === "denoise_img2img");
const values = (node) => Array.from(mode(node).options.values);
const buttons = (node) => node.widgets.filter((widget) => widget.type === "button");
function choose(node, name) { const button = buttons(node).find((widget) => widget.name === name); assert.ok(button, name); button.callback(); }
function assertRoutes(node, enabled) {
  for (const [route, ids] of Object.entries(ROUTES)) for (const id of ids) assert.equal(node.nodes.get(String(id)).mode, enabled.includes(route) ? 0 : 2, `${route} node ${id}`);
  for (const id of COMMON) assert.equal(node.nodes.get(String(id)).mode, 4, `shared node ${id} changed`);
  assert.equal(node.mode, 0, "selector muted itself");
}

 test("unscoped legacy definitions retain the combined route and saved values", () => {
  const h = harness(); const node = h.make({ mode: "img2img + SnapRef", denoise: 0.47 });
  assert.deepEqual(values(node), MODES); assert.equal(buttons(node).length, 4);
  assert.equal(mode(node).value, "img2img + SnapRef"); assert.equal(denoise(node).value, 0.47);
});

test("new main offers three ordered routes with a friendly txt2img label and raw serialized value", () => {
  const h = harness(); const node = h.make({ properties: { aihub_allowed_modes: MAIN } });
  assert.deepEqual(values(node), MAIN);
  assert.deepEqual(buttons(node).map((widget) => widget.name), ["Texto → imagen", "Usar img2img", "Usar SnapRef"]);
  assert.equal(mode(node).value, "txt2img"); assert.equal(mode(node).options.getOptionLabel("txt2img"), "Texto → imagen");
  assert.equal(denoise(node).value, 0.3);
  assert.deepEqual(node.widgets.filter((widget) => widget.options.serialize !== false).map((widget) => widget.value), ["txt2img", 0.3]);
});

test("an old two-route workflow remains scoped to its previous choices", () => {
  const h = harness(); const node = h.make({ properties: { aihub_allowed_modes: PREVIOUS }, mode: "img2img" });
  assert.deepEqual(values(node), PREVIOUS); assert.deepEqual(buttons(node).map((widget) => widget.name), ["Usar img2img", "Usar SnapRef"]);
});

test("creation, configure, add and complete-graph hooks do not duplicate buttons or callbacks", () => {
  const h = harness(); const node = h.make({ properties: { aihub_allowed_modes: MAIN }, denoise: 0.42 });
  const original = new Set(buttons(node));
  for (let index = 0; index < 12; index++) { node.onConfigure(); node.onAdded(); h.extension.loadedGraphNode(node); }
  assert.equal(buttons(node).length, 3); assert.ok(buttons(node).every((widget) => original.has(widget)));
  mode(node).callback("txt2img"); assert.equal(node.callbackCalls, 1); assert.equal(denoise(node).value, 0.42);
});

test("per-instance options do not mutate another node or the backend definition", () => {
  const h = harness(); const restricted = h.make({ properties: { aihub_allowed_modes: MAIN } }); const legacy = h.make();
  restricted.onConfigure(); assert.deepEqual(values(restricted), MAIN); assert.deepEqual(values(legacy), MODES);
  assert.deepEqual(h.sharedOptions, MODES); assert.deepEqual(h.nodeData.input.required.mode[0], MODES);
});

test("workflow property roundtrip and clone keep route policy and the img2img control", () => {
  const h = harness(); const node = h.make({ properties: { aihub_allowed_modes: MAIN, aihub_route_nodes: ROUTES }, mode: "SnapRef", denoise: 0.39 });
  const saved = JSON.parse(JSON.stringify({ properties: node.properties, mode: mode(node).value, denoise: denoise(node).value }));
  const clone = h.make(saved); clone.onConfigure(); h.extension.loadedGraphNode(clone);
  assert.deepEqual(values(clone), MAIN); assert.equal(mode(clone).value, "SnapRef"); assert.equal(denoise(clone).value, 0.39);
  assert.deepEqual(clone.properties.aihub_route_nodes, ROUTES); assertRoutes(clone, ["SnapRef"]);
});

test("classic mutes every declared image/reference node and only enables its empty latent", () => {
  const h = harness(); const node = h.make({ properties: { aihub_allowed_modes: MAIN, aihub_route_nodes: ROUTES } });
  assertRoutes(node, ["txt2img"]);
  assert.equal(node.graph._groups[0].color, "#3c6078"); assert.equal(node.graph._groups[1].color, "#343b42"); assert.equal(node.graph._groups[2].color, "#343b42");
});

test("switching all three routes updates declared modes and never overwrites img2img denoise", () => {
  const h = harness(); const node = h.make({ properties: { aihub_allowed_modes: MAIN, aihub_route_nodes: ROUTES }, denoise: 0.31 });
  choose(node, "Usar img2img"); assertRoutes(node, ["img2img"]); assert.equal(denoise(node).value, 0.31);
  choose(node, "Usar SnapRef"); assertRoutes(node, ["SnapRef"]); assert.equal(denoise(node).value, 0.31);
  choose(node, "Texto → imagen"); assertRoutes(node, ["txt2img"]); assert.equal(denoise(node).value, 0.31);
  assert.equal(node.hooks.before, 3); assert.equal(node.hooks.after, 3); assert.equal(node.graph._groups[3].color, "keep");
});

test("no route map means legacy node modes remain unchanged", () => {
  const h = harness(); const node = h.make({ mode: "SnapRef" }); choose(node, "Texto → imagen");
  for (const target of node.nodes.values()) if (target !== node) assert.equal(target.mode, 4);
});

test("legacy combined mode enables img2img and SnapRef while keeping classic muted", () => {
  const h = harness(); const node = h.make({ properties: { aihub_route_nodes: ROUTES }, mode: "img2img + SnapRef" });
  assertRoutes(node, ["img2img", "SnapRef"]);
  assert.equal(node.graph._groups[0].color, "#343b42"); assert.equal(node.graph._groups[1].color, "#3c6851"); assert.equal(node.graph._groups[2].color, "#625080");
});

test("complete-graph loaded hook reapplies route state after later nodes hydrate", () => {
  const h = harness(); const node = h.make({ properties: { aihub_route_nodes: ROUTES }, routesPresent: false });
  for (const id of Object.values(ROUTES).flat()) node.nodes.set(String(id), { id, mode: 0 });
  h.extension.loadedGraphNode(node); assertRoutes(node, ["txt2img"]);
});

test("only valid declared IDs are touched and the selector never mutes itself", () => {
  const h = harness(); const map = { txt2img: [28, 19, "__proto__", -1, null], img2img: ["4", "14", "15"], SnapRef: ROUTES.SnapRef, arbitrary: COMMON };
  const node = h.make({ properties: { aihub_route_nodes: map } }); assertRoutes(node, ["txt2img"]);
});

test("a removed combined button cannot bypass a newly loaded main policy", () => {
  const h = harness(); const node = h.make(); const stale = buttons(node).find((widget) => widget.name.startsWith("Combinar"));
  node.properties.aihub_allowed_modes = MAIN; node.onConfigure(); stale.callback();
  assert.equal(mode(node).value, "txt2img"); assert.equal(buttons(node).length, 3);
});

test("adding classic to an already-created two-route node puts its action first", () => {
  const h = harness(); const node = h.make({ properties: { aihub_allowed_modes: PREVIOUS }, mode: "img2img" });
  node.properties.aihub_allowed_modes = MAIN; node.onConfigure();
  assert.deepEqual(buttons(node).map((widget) => widget.name), ["Texto → imagen", "Usar img2img", "Usar SnapRef"]); assert.equal(mode(node).value, "img2img");
});

test("old group numbering still highlights the correct route", () => {
  const h = harness(); const node = h.make({ mode: "SnapRef" });
  node.graph._groups = [{ title: "03 · IMG2IMG · previo" }, { title: "04 · SNAPREF · previo" }];
  h.extension.loadedGraphNode(node);
  assert.equal(node.graph._groups[0].color, "#343b42"); assert.equal(node.graph._groups[1].color, "#625080");
});

test("reconstructed widgets remain the target of existing route actions", () => {
  const h = harness(); const node = h.make({ properties: { aihub_allowed_modes: MAIN } }); const previous = mode(node);
  const button = buttons(node).find((widget) => widget.name === "Texto → imagen"); let calls = 0;
  const replacement = { name: "mode", type: "combo", value: "SnapRef", options: { values: [...MODES] }, callback() { calls++; } };
  node.widgets.splice(node.widgets.indexOf(previous), 1, replacement); node.onConfigure(); button.callback();
  assert.equal(mode(node).value, "txt2img"); assert.equal(calls, 1); assert.equal(denoise(node).value, 0.3);
});

function optionalHarness({ initialMode = "txt2img", task = "generate", pose = false } = {}) {
  const setup = harness();
  const route = setup.make({
    properties: {
      aihub_options_node: 32,
      aihub_route_nodes: { ...ROUTES, SnapRef: [16, 25, 26, 27], snapref_latent: [18] },
    },
    mode: initialMode,
  });
  const flags = {
    aihub_mode_node: 19,
    aihub_generate_nodes: [9, 10, 11, 19, 37, 32],
    aihub_pose_nodes: [34, 35, 36],
    aihub_retouch_nodes: [31, 38, 39],
  };
  const controls = {
    id: 32, mode: 0, type: "AIHubAnimaOptions", graph: route.graph, properties: flags,
    widgets: [{ name: "pose", value: pose }, { name: "task", value: task }],
  };
  route.nodes.set("32", controls);
  for (const id of [...flags.aihub_pose_nodes, ...flags.aihub_retouch_nodes, 37]) {
    route.nodes.set(String(id), { id, mode: 4 });
  }
  route.graph._groups.push({ title: "10 · POSE · esqueleto" }, { title: "11 · RETOQUE · máscara" });
  route.graph._nodes = [...route.nodes.values()];
  setup.app.graph = route.graph;
  setup.extension.loadedGraphNode(route);
  setup.extension.loadedGraphNode(controls);
  const change = (name, value) => {
    const widget = controls.widgets.find((item) => item.name === name);
    widget.value = value;
    widget.callback(value);
  };
  const assertIds = (ids, mode) => {
    for (const id of ids) assert.equal(route.nodes.get(String(id)).mode, mode, `node ${id}`);
  };
  return { ...setup, route, controls, flags, change, assertIds };
}

test("default generates from the text route without activating pose or retouch", () => {
  const { assertIds, flags, route, controls } = optionalHarness();
  assertIds([28, 32, ...flags.aihub_generate_nodes], 0);
  assertIds([4, 14, 15, 16, 18, 25, 26, 27, ...flags.aihub_pose_nodes, ...flags.aihub_retouch_nodes], 2);
  assert.equal(route.graph._groups[4].color, "#343b42");
  assert.equal(controls.widgets[1].options.getOptionLabel("retouch"), "Retocar PNG");
});

test("pose is independent of SnapRef and img2img, including their combination", () => {
  const { route, change, assertIds, flags } = optionalHarness();
  change("pose", true);
  assertIds(flags.aihub_pose_nodes, 0);
  assertIds([28], 0);
  choose(route, "Usar SnapRef");
  assertIds([...flags.aihub_pose_nodes, 16, 18, 25, 26, 27], 0);
  assertIds([28], 2);
  choose(route, "Combinar img2img + SnapRef");
  assertIds([...flags.aihub_pose_nodes, 4, 14, 15, 16, 25, 26, 27], 0);
  assertIds([18, 28], 2);
  change("pose", false);
  assertIds(flags.aihub_pose_nodes, 2);
  assertIds([4, 14, 15, 16, 25, 26, 27], 0);
  assert.equal(mode(route).value, "img2img + SnapRef");
});

test("retouch suppresses generation and restores its previous settings after switching back", () => {
  const { route, change, assertIds, flags } = optionalHarness({ initialMode: "SnapRef", pose: true });
  change("task", "retouch");
  assertIds([...flags.aihub_generate_nodes.filter((id) => id !== 32), ...flags.aihub_pose_nodes, 4, 14, 15, 16, 18, 25, 26, 27, 28], 2);
  assertIds([...flags.aihub_retouch_nodes, 32], 0);
  assert.equal(route.graph._groups[5].color, "#775044");
  change("task", "generate");
  assertIds([...flags.aihub_pose_nodes, 16, 18, 25, 26, 27], 0);
  assertIds(flags.aihub_retouch_nodes, 2);
  assertIds([1, 2, 3, 5, 6, 13], 4);
});

test("complete configure restores retouch after later nodes hydrate", () => {
  const { extension, route, controls, flags, assertIds } = optionalHarness({ initialMode: "SnapRef", task: "retouch", pose: true });
  const saved = JSON.parse(JSON.stringify({ task: controls.widgets[1].value, pose: controls.widgets[0].value, properties: controls.properties }));
  assert.equal(saved.task, "retouch");
  assert.equal(saved.pose, true);
  assert.deepEqual(saved.properties, flags);
  route.nodes.get("16").mode = 0;
  route.nodes.get("38").mode = 2;
  extension.afterConfigureGraph();
  assertIds([16, 19, 34, 35, 36], 2);
  assertIds([32, 38], 0);
});


test("guided workflow shows active groups and synchronizes pose before queueing", () => {
  const { extension, route, controls, change, assertIds, flags } = optionalHarness();
  controls.properties.aihub_guided = true;
  extension.loadedGraphNode(controls);
  const poseGroup = route.graph._groups[4];
  const retouchGroup = route.graph._groups[5];
  assert.match(poseGroup.title, / · APAGADO$/);
  assert.equal(controls.widgets[0].label, "Usar guía de pose");
  change("pose", true);
  assert.match(poseGroup.title, / · ACTIVO$/);
  assertIds(flags.aihub_pose_nodes, 0);
  route.nodes.get("35").mode = 2;
  controls.widgets[0].beforeQueued();
  assertIds(flags.aihub_pose_nodes, 0);
  change("task", "retouch");
  controls.widgets[0].beforeQueued();
  assert.match(poseGroup.title, / · APAGADO$/);
  assert.match(retouchGroup.title, / · ACTIVO$/);
  assertIds(flags.aihub_pose_nodes, 2);
  assert.doesNotMatch(poseGroup.title, /ACTIVO ·|APAGADO ·/);
});
