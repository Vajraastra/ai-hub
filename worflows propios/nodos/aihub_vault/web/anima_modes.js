import { app } from "../../scripts/app.js";

const ALL_MODES = ["txt2img", "img2img", "SnapRef", "img2img + SnapRef"];
const ROUTE_NAMES = ["txt2img", "img2img", "SnapRef"];
const BUTTON_NAMES = {
  "txt2img": "Texto → imagen",
  "img2img": "Usar img2img",
  "SnapRef": "Usar SnapRef",
  "img2img + SnapRef": "Combinar img2img + SnapRef",
};
const MODE_BUTTON = "__aihubAnimaModeAction";
const GROUP_COLORS = { txt2img: "#3c6078", img2img: "#3c6851", SnapRef: "#625080", pose: "#704e39", retouch: "#775044" };

function allowedModes(node) {
  const configured = node.properties?.aihub_allowed_modes;
  if (!Array.isArray(configured)) return [...ALL_MODES];
  const modes = ALL_MODES.filter((mode) => configured.includes(mode));
  return modes.length ? modes : [...ALL_MODES];
}

function activeRoutes(value) {
  return value === "img2img + SnapRef" ? ["img2img", "SnapRef"] : ROUTE_NAMES.includes(value) ? [value] : [];
}

function declaredNodeId(value) {
  if (typeof value === "number") return Number.isSafeInteger(value) && value >= 0 ? value : null;
  if (typeof value !== "string") return null;
  return /^(?:0|[1-9][0-9]*|[a-fA-F0-9]{8}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{12})$/.test(value) ? value : null;
}

function linkedNode(node, property) {
  const id = declaredNodeId(node?.properties?.[property]);
  return id === null ? undefined : node.graph?.getNodeById?.(id);
}

function widgetValue(node, name) {
  return node?.widgets?.find((widget) => widget.name === name)?.value;
}

function updateGraph(routeNode, optionsNode) {
  const graph = routeNode?.graph ?? optionsNode?.graph;
  if (!graph) return;
  const generating = widgetValue(optionsNode, "task") !== "retouch";
  const pose = generating && widgetValue(optionsNode, "pose") === true;
  const value = widgetValue(routeNode, "mode");
  const routes = new Set(generating ? activeRoutes(value) : []);
  const mapping = routeNode?.properties?.aihub_route_nodes;
  const declarations = new Map();
  const enabled = new Set();
  const declare = (ids, active, owner) => {
    if (!Array.isArray(ids)) return;
    for (const rawId of ids.slice(0, 1024)) {
      const id = declaredNodeId(rawId);
      if (id === null || String(id) === String(owner?.id) || String(id) === String(optionsNode?.id)) continue;
      const key = String(id);
      declarations.set(key, id);
      if (active) enabled.add(key);
    }
  };
  if (value) {
    for (const route of ROUTE_NAMES) declare(mapping?.[route], routes.has(route), routeNode);
    declare(mapping?.snapref_latent, generating && value === "SnapRef", routeNode);
  }
  declare(optionsNode?.properties?.aihub_pose_nodes, pose, optionsNode);
  declare(optionsNode?.properties?.aihub_generate_nodes, generating, optionsNode);
  declare(optionsNode?.properties?.aihub_retouch_nodes, !generating, optionsNode);
  for (const [key, id] of declarations) {
    const target = graph.getNodeById?.(id);
    if (!target) continue;
    const mode = enabled.has(key) ? 0 : 2;
    if (target.mode !== mode) target.mode = mode;
  }

  const groupRoutes = { TXT2IMG: "txt2img", IMG2IMG: "img2img", SNAPREF: "SnapRef" };
  if (optionsNode) {
    groupRoutes.POSE = "pose";
    groupRoutes.RETOQUE = "retouch";
    if (pose) routes.add("pose");
    if (!generating) routes.add("retouch");
  }
  for (const group of graph._groups ?? graph.groups ?? []) {
    const key = String(group.title || "").match(/^\d+\s*·\s*(\S+)(?:\s|·|$)/)?.[1]?.toUpperCase();
    const route = groupRoutes[key];
    if (typeof route !== "string") continue;
    const active = routes.has(route);
    group.color = active ? GROUP_COLORS[route] : "#343b42";
    if (optionsNode?.properties?.aihub_guided === true) {
      const title = group.title.replace(/ · (?:ACTIVO|APAGADO)$/, "");
      group.title = `${title} · ${active ? "ACTIVO" : "APAGADO"}`;
    }
  }
  graph.setDirtyCanvas?.(true, true);
}

function updateRoute(node) {
  updateGraph(node, linkedNode(node, "aihub_options_node"));
}

function syncOptions(node) {
  for (const name of ["pose", "task"]) {
    const widget = node.widgets?.find((item) => item.name === name);
    if (!widget) continue;
    if (name === "task") {
      widget.options = {
        ...(widget.options || {}),
        getOptionLabel: (value) => value === "retouch" ? "Retocar PNG" : "Generar",
      };
    }
    if (node.properties?.aihub_guided === true) {
      widget.label = name === "pose" ? "Usar guía de pose" : "Tarea";
      if (name === "pose" && !widget.__aihubBeforeQueue) {
        const beforeQueued = widget.beforeQueued;
        widget.beforeQueued = function (...args) {
          const result = beforeQueued?.apply(this, args);
          // Serializar los nodos de la misma manera que indica el interruptor.
          updateGraph(linkedNode(node, "aihub_mode_node"), node);
          return result;
        };
        widget.__aihubBeforeQueue = true;
      }
    }
    if (widget.__aihubModuleCallback) continue;
    const previous = widget.callback;
    widget.callback = function (...values) {
      const result = previous?.apply(this, values);
      updateGraph(linkedNode(node, "aihub_mode_node"), node);
      return result;
    };
    widget.__aihubModuleCallback = true;
  }
  updateGraph(linkedNode(node, "aihub_mode_node"), node);
}

function syncModeControls(node) {
  const mode = node.widgets?.find((widget) => widget.name === "mode");
  if (!mode) return;
  const allowed = allowedModes(node);
  if (node.properties?.aihub_guided === true) {
    mode.label = "Entrada";
    const denoise = node.widgets.find((widget) => widget.name === "denoise_img2img");
    if (denoise) denoise.label = "Denoise de img2img";
  }
  // Option labels do not change serialized values or backend enum names.
  mode.options = { ...(mode.options || {}), values: [...allowed],
    getOptionLabel: (value) => value === "txt2img" ? "Texto → imagen" : String(value ?? "") };

  if (node.__aihubModeCallbackWidget !== mode) {
    const previous = mode.callback;
    mode.callback = function (...values) {
      const result = previous?.apply(this, values);
      updateRoute(node);
      return result;
    };
    node.__aihubModeCallbackWidget = mode;
  }

  const seen = new Set();
  let resized = false;
  for (let index = node.widgets.length - 1; index >= 0; index--) {
    const widget = node.widgets[index];
    const value = widget[MODE_BUTTON];
    if (value === undefined) continue;
    if (!allowed.includes(value) || seen.has(value)) {
      node.widgets.splice(index, 1);
      resized = true;
    } else seen.add(value);
  }
  for (const value of allowed) {
    if (seen.has(value)) continue;
    const button = node.addWidget("button", BUTTON_NAMES[value], null, () => {
      if (!allowedModes(node).includes(value)) return;
      const currentMode = node.widgets?.find((widget) => widget.name === "mode");
      if (!currentMode) return;
      const previous = currentMode.value;
      node.graph?.beforeChange?.();
      currentMode.value = value;
      currentMode.callback?.(value);
      node.graph?.afterChange?.();
      if (previous !== value) node.graph?.setDirtyCanvas?.(true, true);
    }, { serialize: false });
    button[MODE_BUTTON] = value;
    resized = true;
  }
  const orderedButtons = allowed.map((value) => node.widgets.find((widget) => widget[MODE_BUTTON] === value));
  const currentButtons = node.widgets.filter((widget) => widget[MODE_BUTTON] !== undefined);
  if (orderedButtons.some((widget, index) => widget !== currentButtons[index])) {
    const anchor = Math.min(...currentButtons.map((widget) => node.widgets.indexOf(widget)));
    for (const widget of currentButtons) node.widgets.splice(node.widgets.indexOf(widget), 1);
    node.widgets.splice(anchor, 0, ...orderedButtons);
    resized = true;
  }
  if (resized && node.computeSize && node.setSize) {
    const size = node.computeSize();
    node.setSize([Math.max(node.size?.[0] || 0, size[0]), size[1]]);
  }
  // The complete-graph loaded hook repeats this after all node modes hydrate.
  updateRoute(node);
}

app.registerExtension({
  name: "AIHub.AnimaMode",
  async beforeRegisterNodeDef(nodeType, nodeData) {
    const sync = nodeData.name === "AIHubAnimaMode" ? syncModeControls
      : nodeData.name === "AIHubAnimaOptions" ? syncOptions : null;
    if (!sync) return;
    for (const hook of ["onNodeCreated", "onConfigure", "onAdded"]) {
      const previous = nodeType.prototype[hook];
      nodeType.prototype[hook] = function (...args) {
        const result = previous?.apply(this, args);
        sync(this);
        return result;
      };
    }
  },
  loadedGraphNode(node) {
    const type = node.comfyClass ?? node.type;
    if (type === "AIHubAnimaMode") syncModeControls(node);
    if (type === "AIHubAnimaOptions") syncOptions(node);
  },
  afterConfigureGraph() {
    for (const node of app.graph?._nodes ?? []) {
      if ((node.comfyClass ?? node.type) === "AIHubAnimaOptions") syncOptions(node);
    }
  },
});
