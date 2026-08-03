(function flybaseMinimalUi() {
  "use strict";

  const cfg = window.FLYBASE_SLEEK || {};
  const uiProfile = cfg.uiProfile || "minimal";
  const minimalRendererEnabled = cfg.minimalRendererEnabled !== false && uiProfile === "minimal";
  const advancedDrawerEnabled = cfg.advancedDrawerEnabled !== false;
  const defaultColor = cfg.defaultColor || "cell_type_v2";
  const defaultLayout = cfg.defaultLayout || "X_umap";
  const dataBase = String(cfg.minimalDataBase || "/flybase-ui/data/").replace(/\/?$/, "/");
  const minimalDefaultEmbedding = (cfg.minimalDefaultEmbedding || "umap").replace(/^X_/, "");
  const configuredStainFields = cfg.stainFields || [
    "cell_type_v2",
    "cell_type_v2_broad",
    "cell_type_v2_fine",
    "tissue",
    "sex",
    "age",
    "sex_age",
    "dataset",
    "leiden_res0_2",
    "leiden_res0_5",
    "leiden_res1",
  ];
  const configuredSubsetFields = cfg.subsetFields || [
    "cell_type_v2",
    "cell_type_v2_broad",
    "cell_type_v2_fine",
    "tissue",
    "sex",
    "age",
    "sex_age",
    "dataset",
    "cell_type_v2_resolution",
    "cell_type_v2_broad_confidence",
    "cell_type_v2_fine_confidence",
    "leiden_res0_5",
  ];
  const MISSING_CODE = 65535;
  const MAX_DEVICE_PIXEL_RATIO = 2;

  // Cell selection (Shift+drag box select)
  let selectedIndices = new Set();
  let isSelecting = false;
  let selectBoxStart = null;
  let selectBox = null;
  let highlightActive = false;

  let schema = null;
  let xy = null;
  let nObs = 0;
  let fields = new Map();
  let loadPromise = null;
  let loadError = "";
  let advancedOpen = false;
  // When the minimal sidecar fails to load we fall back to the native CELLxGENE
  // UI: the custom canvas is removed and native portals are never suppressed, so
  // the collaborator always has a working viewer (gene search, DE, embeddings).
  let minimalFallback = false;
  let activeStainField = defaultColor;
  let activeSubsetField = "sex";
  let subsetMode = "include";
  let subsetChosen = new Set();
  let subsetStateField = null;
  let subsetPanelOpen = false;
  let subsetSearch = "";
  let draftFilters = new Map();
  let appliedFilters = new Map();
  let visibleCount = 0;
  let dirtyFilters = false;
  let labelsEnabled = false;
  let labelCentroids = [];
  let toolbar = null;
  let host = null;
  let canvas = null;
  let labelLayer = null;
  let statusNode = null;
  let tooltip = null;
  let pinnedCell = null;
  let gl = null;
  let glProgram = null;
  let posBuffer = null;
  let colorBuffer = null;
  let posLocation = -1;
  let colorLocation = -1;
  let fitLocation = null;
  let zoomLocation = null;
  let panLocation = null;
  let pointSizeLocation = null;
  let renderPositions = null;
  let renderColors = null;
  let renderScheduled = false;
  let lastHoverAt = 0;
  let nativeLayoutAttempts = 0;
  let portalObserver = null;
  let dragging = false;
  let dragX = 0;
  let dragY = 0;
  const camera = { zoom: 1, panX: 0, panY: 0 };

  // The custom WebGL renderer only "owns" the screen once its sidecar data has
  // loaded. Until then (and forever, if the load fails) the native CELLxGENE UI
  // must stay visible and usable — otherwise a sidecar hiccup leaves a dark dead
  // screen with no escape.
  function customRendererActive() {
    return minimalRendererEnabled && !minimalFallback && !!xy && !!schema;
  }

  function setupDocument() {
    const customActive = customRendererActive();
    const minimalClass = uiProfile === "minimal" && !minimalFallback;
    document.documentElement.classList.add("flybase-sleek");
    document.documentElement.classList.toggle("flybase-ui-minimal", minimalClass);
    document.documentElement.classList.toggle("flybase-advanced-open", advancedOpen);
    document.documentElement.classList.toggle("flybase-custom-renderer", customActive);
    document.documentElement.classList.toggle("flybase-data-ready", !!xy && !!schema);
    document.documentElement.classList.toggle("flybase-minimal-fallback", minimalFallback);
    if (document.body) {
      document.body.classList.add("flybase-sleek");
      document.body.classList.toggle("flybase-ui-minimal", minimalClass);
      document.body.classList.toggle("flybase-advanced-open", advancedOpen);
      document.body.classList.toggle("flybase-custom-renderer", customActive);
      document.body.classList.toggle("flybase-data-ready", !!xy && !!schema);
      document.body.classList.toggle("flybase-minimal-fallback", minimalFallback);
    }
    suppressNativePortals();
  }

  function suppressNativePortals() {
    // Only hide the native overlays while the custom renderer is genuinely in
    // control (data loaded, not in fallback, advanced drawer closed). Suppressing
    // before the sidecar is ready — or after it failed — would hide the only
    // working UI.
    const suppress = customRendererActive() && !advancedOpen;
    document.querySelectorAll(".bp3-portal, .bp3-overlay").forEach((node) => {
      if (suppress) {
        node.dataset.flybaseSuppressed = "true";
        node.setAttribute("aria-hidden", "true");
        if ("inert" in node) node.inert = true;
        if (node.contains(document.activeElement)) {
          document.activeElement.blur();
        }
      } else if (node.dataset.flybaseSuppressed === "true") {
        delete node.dataset.flybaseSuppressed;
        node.removeAttribute("aria-hidden");
        if ("inert" in node) node.inert = false;
      }
    });
  }

  function observeNativePortals() {
    if (portalObserver || !document.documentElement) return;
    portalObserver = new MutationObserver(() => suppressNativePortals());
    portalObserver.observe(document.documentElement, { childList: true, subtree: true });
  }

  function cssEscape(value) {
    if (window.CSS && typeof window.CSS.escape === "function") {
      return window.CSS.escape(value);
    }
    return String(value).replace(/["\\]/g, "\\$&");
  }

  function fieldLabel(field) {
    const meta = fields.get(field);
    if (meta && meta.label) return meta.label;
    const replacements = {
      cell_type_v2: "Cell type",
      cell_type_v2_broad: "Broad cell type",
      cell_type_v2_fine: "Fine cell type",
      cell_type_v2_resolution: "Annotation resolution",
      cell_type_v2_broad_confidence: "Broad confidence",
      cell_type_v2_fine_confidence: "Fine confidence",
      leiden_res0_2: "Leiden 0.2",
      leiden_res0_5: "Leiden 0.5",
      leiden_res1: "Leiden 1.0",
      sex_age: "Sex + age",
    };
    if (replacements[field]) return replacements[field];
    return field.replace(/^cell_type_v2_/, "").replace(/_/g, " ");
  }

  function valueLabel(value) {
    return value === "" ? "(blank)" : value;
  }

  function buttonText(node) {
    return (node.textContent || "").replace(/\s+/g, " ").trim();
  }

  function layoutAliases(layout) {
    const raw = String(layout || "").trim();
    const compact = raw.replace(/^X_/, "");
    const spaced = compact.replace(/_/g, " ");
    return Array.from(new Set([raw, compact, spaced, compact.toUpperCase(), spaced.toUpperCase()]));
  }

  // Drive CELLxGENE's native "Embedding Choice" control to the configured default
  // layout. In cellxgene 1.3.0 the chooser is a Blueprint popover opened by a
  // single button (data-testid="layout-choice"); the embeddings themselves are
  // radio <input>s whose value is the bare layout name (e.g. "umap", "umap_pca").
  // There is NO per-embedding testid like "layout-umap", so we must open the
  // popover and pick the radio by value. Legacy testids are tried first for
  // forward/backward compatibility; a label-text match is the final fallback.
  function radioForLayout() {
    const aliases = layoutAliases(defaultLayout).map((a) => a.toLowerCase());
    const radios = Array.from(
      document.querySelectorAll('input[type="radio"]')
    );
    return radios.find((radio) => {
      const value = String(radio.value || "").toLowerCase();
      if (aliases.includes(value)) return true;
      // Some builds put the name only in the label text next to the radio.
      const label = radio.closest("label") || radio.parentElement;
      const text = label ? buttonText(label).toLowerCase() : "";
      return aliases.some((alias) => text === alias);
    });
  }

  function clickDefaultLayout() {
    if (!defaultLayout || nativeLayoutAttempts > 40) return;
    nativeLayoutAttempts += 1;
    const layoutName = defaultLayout.replace(/^X_/, "");

    // (1) Forward-compat: a direct per-embedding testid if a future build adds one.
    const directSelectors = [
      `[data-testid="${cssEscape("layout-" + layoutName)}"]`,
      `[data-testid="${cssEscape("layout-choice-" + layoutName)}"]`,
      `[data-testid="${cssEscape("layout-" + defaultLayout)}"]`,
      `[data-testid="${cssEscape("layout-choice-" + defaultLayout)}"]`,
    ];
    for (const selector of directSelectors) {
      const direct = document.querySelector(selector);
      if (direct) {
        direct.click();
        nativeLayoutAttempts = 999;
        return;
      }
    }

    // (2) cellxgene 1.3.0 path: a radio may already be present (popover open). If
    // so, pick it. Otherwise open the chooser popover and retry on the next tick.
    // Only open the popover when the native UI is actually on screen (native mode
    // or the full viewer drawer open) — in the minimal renderer the custom canvas
    // draws its own UMAP, so poking the native chooser just spawns a portal that
    // we immediately suppress.
    const nativeVisible = !minimalRendererEnabled || minimalFallback || advancedOpen;
    let radio = radioForLayout();
    if (!radio && nativeVisible) {
      const chooser = document.querySelector('[data-testid="layout-choice"]');
      if (chooser) {
        chooser.click();
        radio = radioForLayout();
      }
    }
    if (radio) {
      if (!radio.checked) radio.click();
      nativeLayoutAttempts = 999;
      return;
    }

    // (3) Last resort: any control whose visible text equals an alias.
    const aliases = layoutAliases(defaultLayout);
    const controls = Array.from(
      document.querySelectorAll('button, [role="button"], [role="menuitem"], .bp3-menu-item')
    );
    const target = controls.find((control) => {
      const text = buttonText(control).toLowerCase();
      return aliases.some((alias) => text === alias.toLowerCase());
    });
    if (target) {
      target.click();
      nativeLayoutAttempts = 999;
    }
  }

  function normalizeUrl(file) {
    return dataBase + String(file).replace(/^\/+/, "");
  }

  function fetchJson(file) {
    return fetch(normalizeUrl(file), { cache: "no-store" }).then((response) => {
      if (!response.ok) throw new Error(`${file} returned HTTP ${response.status}`);
      return response.json();
    });
  }

  function fetchBuffer(file) {
    return fetch(normalizeUrl(file), { cache: "no-store" }).then((response) => {
      if (!response.ok) throw new Error(`${file} returned HTTP ${response.status}`);
      return response.arrayBuffer();
    });
  }

  function hslToRgb(h, s, l) {
    const hue = (((h % 360) + 360) % 360) / 360;
    const sat = Math.max(0, Math.min(1, s));
    const light = Math.max(0, Math.min(1, l));
    if (sat === 0) {
      const gray = Math.round(light * 255);
      return [gray, gray, gray];
    }
    const q = light < 0.5 ? light * (1 + sat) : light + sat - light * sat;
    const p = 2 * light - q;
    const hueToRgb = (t0) => {
      let t = t0;
      if (t < 0) t += 1;
      if (t > 1) t -= 1;
      if (t < 1 / 6) return p + (q - p) * 6 * t;
      if (t < 1 / 2) return q;
      if (t < 2 / 3) return p + (q - p) * (2 / 3 - t) * 6;
      return p;
    };
    return [
      Math.round(hueToRgb(hue + 1 / 3) * 255),
      Math.round(hueToRgb(hue) * 255),
      Math.round(hueToRgb(hue - 1 / 3) * 255),
    ];
  }

  function parseColor(value, index) {
    const color = String(value || "").trim();
    let match = color.match(/^#([0-9a-f]{6})$/i);
    if (match) {
      const raw = parseInt(match[1], 16);
      return [(raw >> 16) & 255, (raw >> 8) & 255, raw & 255, 220];
    }
    match = color.match(/^#([0-9a-f]{3})$/i);
    if (match) {
      const chars = match[1].split("");
      return chars.map((char) => parseInt(char + char, 16)).concat(220);
    }
    match = color.match(/^hsl\(\s*([0-9.]+)\s*,\s*([0-9.]+)%\s*,\s*([0-9.]+)%\s*\)$/i);
    if (match) {
      return hslToRgb(Number(match[1]), Number(match[2]) / 100, Number(match[3]) / 100).concat(220);
    }
    const fallbackHue = (index * 137.508) % 360;
    return hslToRgb(fallbackHue, 0.62, 0.55).concat(220);
  }

  function valuesForField(field) {
    const meta = fields.get(field);
    return meta ? meta.categories.slice() : [];
  }

  function availableStainFields() {
    const schemaFields = schema ? schema.stainFields || [] : [];
    const configured = configuredStainFields.filter((field) => fields.has(field));
    return Array.from(new Set(configured.length ? configured : schemaFields.filter((field) => fields.has(field))));
  }

  function availableSubsetFields() {
    const schemaFields = schema ? schema.subsetFields || [] : [];
    const configured = configuredSubsetFields.filter((field) => fields.has(field));
    return Array.from(new Set(configured.length ? configured : schemaFields.filter((field) => fields.has(field))));
  }

  function cloneFilters(source) {
    const next = new Map();
    source.forEach((filter, field) => {
      next.set(field, { mode: filter.mode, values: new Set(filter.values) });
    });
    return next;
  }

  function filtersEqual(left, right) {
    if (left.size !== right.size) return false;
    for (const [field, filter] of left) {
      const other = right.get(field);
      if (!other || other.mode !== filter.mode || other.values.size !== filter.values.size) return false;
      for (const value of filter.values) {
        if (!other.values.has(value)) return false;
      }
    }
    return true;
  }

  function updateDirtyState() {
    dirtyFilters = !filtersEqual(draftFilters, appliedFilters);
    if (toolbar) {
      toolbar.classList.toggle("flybase-dirty", dirtyFilters);
      const go = toolbar.querySelector(".flybase-subset-go");
      const cancel = toolbar.querySelector(".flybase-subset-cancel");
      if (go) go.disabled = !dirtyFilters;
      if (cancel) cancel.disabled = !dirtyFilters;
    }
  }

  function normalizeDraftFilter(field) {
    const values = valuesForField(field);
    const valid = new Set(values);
    const chosen = new Set(Array.from(subsetChosen).filter((value) => valid.has(value)));
    if (subsetMode === "include" && chosen.size === values.length) {
      draftFilters.delete(field);
    } else if (subsetMode === "exclude" && chosen.size === 0) {
      draftFilters.delete(field);
    } else {
      draftFilters.set(field, { mode: subsetMode, values: chosen });
    }
  }

  function syncEditorFromDraft(force) {
    const subsetFields = availableSubsetFields();
    if (!subsetFields.includes(activeSubsetField)) {
      activeSubsetField = subsetFields.includes("sex") ? "sex" : subsetFields[0] || "";
      force = true;
    }
    if (!activeSubsetField) return;
    if (force || subsetStateField !== activeSubsetField) {
      const filter = draftFilters.get(activeSubsetField);
      subsetMode = filter ? filter.mode : "include";
      subsetChosen = filter ? new Set(filter.values) : new Set(valuesForField(activeSubsetField));
      subsetStateField = activeSubsetField;
      subsetSearch = "";
    }
  }

  function updateDraftFromEditor() {
    syncEditorFromDraft(false);
    normalizeDraftFilter(activeSubsetField);
    updateDirtyState();
    renderToolbar();
  }

  function shownCountFor(field, filterMap) {
    const values = valuesForField(field);
    const filter = filterMap.get(field);
    if (!filter) return values.length;
    return filter.mode === "include" ? filter.values.size : values.length - filter.values.size;
  }

  function summaryForActiveField() {
    const values = valuesForField(activeSubsetField);
    if (!values.length) return schema ? "No values" : "Loading";
    const selected = subsetMode === "include" ? subsetChosen.size : values.length - subsetChosen.size;
    if (selected === values.length) return `All ${values.length}`;
    if (selected === 0) return "None";
    return `${selected} of ${values.length}`;
  }

  function filterDescription(field, filter) {
    const values = Array.from(filter.values).map(valueLabel);
    const shown = shownCountFor(field, draftFilters);
    const prefix = filter.mode === "include" ? "" : "not ";
    const shortValues = values.slice(0, 2).join(", ");
    const suffix = values.length > 2 ? ` +${values.length - 2}` : "";
    return `${fieldLabel(field)}: ${prefix}${shortValues}${suffix} (${shown} shown)`;
  }

  function formatCount(value) {
    return new Intl.NumberFormat("en-US").format(value);
  }

  function emitMapContext() {
    if (!window.parent || window.parent === window) return;
    const filters = {};
    appliedFilters.forEach((filter, field) => {
      filters[field] = { mode: filter.mode, values: Array.from(filter.values) };
    });
    const context = {
      renderer: customRendererActive() ? "fast_explorer" : "native_cellxgene",
      n_obs: nObs,
      visible_count: visibleCount,
      stain_field: activeStainField,
      subset_field: activeSubsetField,
      filters,
      camera: { zoom: camera.zoom, pan_x: camera.panX, pan_y: camera.panY },
    };
    if (selectedIndices.size > 0) {
      const labelMeta = fields.get(activeStainField);
      const summary = {};
      if (labelMeta) {
        for (const idx of selectedIndices) {
          const code = labelMeta.codes[idx];
          if (code !== MISSING_CODE) {
            const cat = labelMeta.categories[code];
            summary[cat] = (summary[cat] || 0) + 1;
          }
        }
      }
      const topTypes = Object.entries(summary)
        .sort((a, b) => b[1] - a[1])
        .slice(0, 5)
        .map(([name, count]) => ({ name, count }));
      context.selection = {
        total_selected: selectedIndices.size,
        visible_count: visibleCount,
        cell_types: topTypes,
      };
    }
    window.parent.postMessage({ type: "flybase-map-context", context }, window.location.origin);
  }

  function emitMapActionResult(action, status, detail) {
    if (!window.parent || window.parent === window) return;
    window.parent.postMessage({ type: "flybase-map-action-result", action, status, detail }, window.location.origin);
  }

  function dataPointToClip(x, y, fitX, fitY) {
    return {
      x: ((x - 0.5) * fitX) * camera.zoom + camera.panX,
      y: -((y - 0.5) * fitY) * camera.zoom + camera.panY,
    };
  }

  function findNearestDataPoint(event) {
    if (!canvas || !xy || !nObs) return null;
    const rect = canvas.getBoundingClientRect();
    const minDim = Math.min(rect.width, rect.height);
    const fitX = (2 * minDim * 0.92) / rect.width;
    const fitY = (2 * minDim * 0.92) / rect.height;
    const mouse = clipPointFromEvent(event);
    const targetX = ((mouse.x - camera.panX) / camera.zoom) / fitX + 0.5;
    const targetY = 0.5 - ((mouse.y - camera.panY) / camera.zoom) / fitY;
    const predicates = buildFilterPredicates();
    let nearest = -1;
    let nearestDistance = Infinity;
    for (let index = 0; index < nObs; index += 1) {
      if (!passesPredicates(index, predicates)) continue;
      const dx = xy[index * 2] - targetX;
      const dy = xy[index * 2 + 1] - targetY;
      const distance = dx * dx + dy * dy;
      if (distance < nearestDistance) {
        nearest = index;
        nearestDistance = distance;
      }
    }
    if (nearest < 0) return null;
    // Convert data-space distance to on-screen pixels so the hover radius is
    // meaningful at every zoom level.
    const p = dataPointToClip(xy[nearest * 2], xy[nearest * 2 + 1], fitX, fitY);
    const screenDx = ((p.x - mouse.x) / 2) * rect.width;
    const screenDy = -((p.y - mouse.y) / 2) * rect.height;
    const screenDist = Math.sqrt(screenDx * screenDx + screenDy * screenDy);
    return { index: nearest, screenDist };
  }

  function tooltipHtmlForCell(index) {
    let html = `<strong style=\"color:var(--fly-accent)\">Cell ${index}</strong><br>`;
    fields.forEach((meta, field) => {
      const code = meta.codes[index];
      if (code !== MISSING_CODE && meta.categories[code] !== undefined) {
        html += `<span style=\"color:var(--fly-muted)\">${fieldLabel(field)}:</span> ${valueLabel(meta.categories[code])}<br>`;
      }
    });
    return html;
  }

  function updateTooltip(event, index, pinned) {
    if (!tooltip) return;
    if (index == null || index < 0) {
      if (!pinned) tooltip.style.display = "none";
      return;
    }
    tooltip.innerHTML = tooltipHtmlForCell(index) + (pinned ? '<br><em style="color:var(--fly-accent)">(pinned)</em>' : '');
    // Make the tooltip visible before measuring so the first clamp uses real
    // dimensions (offsetWidth/Height are 0 while display is none).
    tooltip.style.display = "block";
    const margin = 12;
    const width = tooltip.offsetWidth || 280;
    const height = tooltip.offsetHeight || 120;
    let left = event.clientX + margin;
    let top = event.clientY + margin;
    if (left + width > window.innerWidth) left = event.clientX - width - margin;
    if (top + height > window.innerHeight) top = event.clientY - height - margin;
    left = Math.max(4, left);
    top = Math.max(4, top);
    tooltip.style.left = `${left}px`;
    tooltip.style.top = `${top}px`;
  }

  function emitHover(event) {
    if (!customRendererActive()) return;
    const now = performance.now();
    if (now - lastHoverAt < 80) return;
    lastHoverAt = now;
    const result = findNearestDataPoint(event);
    if (!result || result.screenDist > 12) {
      if (!pinnedCell) updateTooltip(event, null, false);
      return;
    }
    if (!pinnedCell || pinnedCell.index !== result.index) {
      updateTooltip(event, result.index, false);
    }
    if (window.parent && window.parent !== window) {
      const values = {};
      fields.forEach((meta, field) => {
        const code = meta.codes[result.index];
        if (code !== MISSING_CODE && meta.categories[code] !== undefined) values[field] = valueLabel(meta.categories[code]);
      });
      window.parent.postMessage({
        type: "flybase-map-hover",
        hover: { cell_index: result.index, x: xy[result.index * 2], y: xy[result.index * 2 + 1], values },
      }, window.location.origin);
    }
  }

  function handleAssistantAction(event) {
    if (event.origin !== window.location.origin || event.source !== window.parent) return;
    if (event.data?.type === "flybase-request-map-context") {
      emitMapContext();
      return;
    }
    if (event.data?.type !== "flybase-assistant-action") return;
    const action = event.data.action || {};
    if (action.type === "reset_view") {
      resetCamera();
      emitMapActionResult(action.type, "applied", "The fast explorer view was reset.");
      return;
    }
    if (action.type === "set_stain") {
      if (!availableStainFields().includes(action.field)) {
        emitMapActionResult(action.type, "unsupported", `Unknown stain field: ${action.field}`);
        return;
      }
      activeStainField = action.field;
      rebuildRenderBuffers();
      renderToolbar();
      emitMapActionResult(action.type, "applied", `Staining by ${fieldLabel(activeStainField)}.`);
      return;
    }
    if (action.type === "apply_subset") {
      const field = String(action.field || "");
      const values = Array.isArray(action.values) ? action.values.map(String) : [];
      const valid = new Set(valuesForField(field));
      if (!availableSubsetFields().includes(field) || !values.length || values.some((value) => !valid.has(value))) {
        emitMapActionResult(action.type, "unsupported", "The requested subset field or value is unavailable in this view.");
        return;
      }
      const mode = action.mode === "exclude" ? "exclude" : "include";
      appliedFilters.set(field, { mode, values: new Set(values) });
      draftFilters = cloneFilters(appliedFilters);
      activeSubsetField = field;
      clearSelection();
      syncEditorFromDraft(true);
      updateDirtyState();
      rebuildRenderBuffers();
      renderToolbar();
      emitMapActionResult(action.type, "applied", `Subset applied to ${fieldLabel(field)}.`);
      return;
    }
    if (action.type === "zoom_to_cells") {
      if (selectedIndices.size === 0) {
        emitMapActionResult(action.type, "unsupported", "No cells selected. Select cells first with Shift+drag.");
        return;
      }
      zoomToSelection();
      emitMapActionResult(action.type, "applied", `Zoomed to ${selectedIndices.size} selected cell(s).`);
      return;
    }
    if (action.type === "highlight_subset") {
      if (action.field && availableSubsetFields().includes(action.field) && Array.isArray(action.values)) {
        appliedFilters.set(action.field, { mode: "include", values: new Set(action.values.map(String)) });
        draftFilters = cloneFilters(appliedFilters);
        clearSelection();
        syncEditorFromDraft(true);
        updateDirtyState();
        rebuildRenderBuffers();
        renderToolbar();
        emitMapActionResult(action.type, "applied", `Highlighted ${action.values.length} value(s) in ${fieldLabel(action.field)}.`);
      } else {
        highlightActive = !highlightActive;
        rebuildRenderBuffers();
        emitMapActionResult(action.type, "applied", highlightActive ? "Selection highlighted." : "Highlight cleared.");
      }
      return;
    }
    if (action.type === "clear_selection") {
      clearSelection();
      emitMapActionResult(action.type, "applied", "Selection cleared.");
      return;
    }
    if (action.type === "create_bag_from_selection") {
      if (selectedIndices.size === 0) {
        emitMapActionResult(action.type, "unsupported", "No cells selected.");
        return;
      }
      if (!window.parent || window.parent === window) return;
      window.parent.postMessage({
        type: "flybase-create-bag-from-selection",
        selection: { total_selected: selectedIndices.size },
      }, window.location.origin);
      emitMapActionResult(action.type, "applied", `Bag creation requested for ${selectedIndices.size} cells.`);
      return;
    }
    emitMapActionResult(action.type || "unknown", "unsupported", "This viewer does not support that action yet.");
  }

  function setStatus(message) {
    if (statusNode) statusNode.textContent = message;
  }

  function ensureHost() {
    if (host) return host;
    host = document.createElement("div");
    host.className = "flybase-umap-host";
    host.innerHTML = [
      '<canvas class="flybase-umap-canvas" aria-label="UMAP"></canvas>',
      '<div class="flybase-label-layer" aria-hidden="true"></div>',
      '<div class="flybase-umap-status">Loading UMAP</div>',
      '<div class="flybase-tooltip" role="tooltip" style="display:none"></div>',
      '<div class="flybase-selection-box" style="display:none;position:absolute;border:1px solid rgba(0,184,148,0.7);background:rgba(0,184,148,0.08);pointer-events:none;z-index:10"></div>',
    ].join("");
    document.body.appendChild(host);
    canvas = host.querySelector(".flybase-umap-canvas");
    labelLayer = host.querySelector(".flybase-label-layer");
    statusNode = host.querySelector(".flybase-umap-status");
    tooltip = host.querySelector(".flybase-tooltip");
    selectBox = host.querySelector(".flybase-selection-box");
    installCanvasHandlers();
    return host;
  }

  function ensureToolbar() {
    if (toolbar) return toolbar;
    toolbar = document.createElement("div");
    toolbar.className = "flybase-minimal-toolbar";
    toolbar.innerHTML = [
      '<div class="flybase-control flybase-stain-control">',
      '<label for="flybase-stain-select">Stain by</label>',
      '<select id="flybase-stain-select"></select>',
      "</div>",
      '<div class="flybase-control flybase-subset-control">',
      '<label for="flybase-subset-field">Subset cells</label>',
      '<div class="flybase-subset-line">',
      '<select id="flybase-subset-field"></select>',
      '<select id="flybase-subset-mode" aria-label="Subset mode">',
      '<option value="include">Include</option>',
      '<option value="exclude">Exclude</option>',
      "</select>",
      '<button type="button" class="flybase-subset-summary" aria-expanded="false"></button>',
      '<button type="button" class="flybase-subset-go">Go</button>',
      '<button type="button" class="flybase-subset-reset">Reset</button>',
      '<button type="button" class="flybase-subset-cancel">Cancel</button>',
      "</div>",
      '<div class="flybase-subset-chips"></div>',
      '<div class="flybase-subset-panel">',
      '<input class="flybase-subset-search" type="search" spellcheck="false" placeholder="Search values">',
      '<div class="flybase-subset-actions">',
      '<button type="button" data-action="all">Select all</button>',
      '<button type="button" data-action="clear">Clear</button>',
      "</div>",
      '<div class="flybase-subset-values"></div>',
      '<div class="flybase-subset-status"></div>',
      "</div>",
      "</div>",
      '<button type="button" class="flybase-label-toggle" aria-pressed="false" title="Show cell type labels">Labels</button>',
      '<div class="flybase-zoom-controls" role="group" aria-label="UMAP zoom controls">',
      '<button type="button" class="flybase-zoom-out" title="Zoom out" aria-label="Zoom out">−</button>',
      '<button type="button" class="flybase-zoom-reset" title="Reset view" aria-label="Reset view">Fit</button>',
      '<button type="button" class="flybase-zoom-in" title="Zoom in" aria-label="Zoom in">+</button>',
      '</div>',
      '<button type="button" class="flybase-advanced-toggle" aria-pressed="false"',
      ' title="Open the full CELLxGENE viewer: search genes, switch embeddings, run differential expression">',
      "Full viewer</button>",
      '<span class="flybase-toolbar-hint">Fast explorer — stain by metadata. For genes / DE / t-SNE, open the full viewer.</span>',
    ].join("");
    document.body.appendChild(toolbar);

    toolbar.querySelector("#flybase-stain-select").addEventListener("change", (event) => {
      activeStainField = event.target.value;
      rebuildRenderBuffers();
      renderToolbar();
    });
    toolbar.querySelector("#flybase-subset-field").addEventListener("change", (event) => {
      activeSubsetField = event.target.value;
      subsetStateField = null;
      subsetPanelOpen = true;
      syncEditorFromDraft(true);
      renderToolbar();
    });
    toolbar.querySelector("#flybase-subset-mode").addEventListener("change", (event) => {
      const values = valuesForField(activeSubsetField);
      const currentlyShown = subsetMode === "include"
        ? new Set(subsetChosen)
        : new Set(values.filter((value) => !subsetChosen.has(value)));
      subsetMode = event.target.value;
      subsetChosen = subsetMode === "include"
        ? currentlyShown
        : new Set(values.filter((value) => !currentlyShown.has(value)));
      updateDraftFromEditor();
    });
    toolbar.querySelector(".flybase-subset-summary").addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      subsetPanelOpen = !subsetPanelOpen;
      renderToolbar();
    });
    toolbar.querySelector(".flybase-subset-go").addEventListener("click", () => {
      appliedFilters = cloneFilters(draftFilters);
      subsetPanelOpen = false;
      updateDirtyState();
      rebuildRenderBuffers();
      renderToolbar();
    });
    toolbar.querySelector(".flybase-subset-reset").addEventListener("click", () => {
      draftFilters.clear();
      appliedFilters.clear();
      subsetStateField = null;
      subsetPanelOpen = false;
      syncEditorFromDraft(true);
      updateDirtyState();
      rebuildRenderBuffers();
      renderToolbar();
    });
    toolbar.querySelector(".flybase-subset-cancel").addEventListener("click", () => {
      draftFilters = cloneFilters(appliedFilters);
      subsetStateField = null;
      subsetPanelOpen = false;
      syncEditorFromDraft(true);
      updateDirtyState();
      renderToolbar();
    });
    toolbar.querySelector(".flybase-subset-search").addEventListener("input", (event) => {
      subsetSearch = event.target.value;
      renderSubsetPanel();
    });
    toolbar.querySelector('[data-action="all"]').addEventListener("click", () => {
      subsetChosen = new Set(valuesForField(activeSubsetField));
      updateDraftFromEditor();
    });
    toolbar.querySelector('[data-action="clear"]').addEventListener("click", () => {
      subsetChosen = new Set();
      updateDraftFromEditor();
    });
    toolbar.querySelector(".flybase-label-toggle").addEventListener("click", () => {
      labelsEnabled = !labelsEnabled;
      renderLabels();
      renderToolbar();
    });
    toolbar.querySelector(".flybase-zoom-out").addEventListener("click", () => zoomAtClip(1 / 1.35));
    toolbar.querySelector(".flybase-zoom-in").addEventListener("click", () => zoomAtClip(1.35));
    toolbar.querySelector(".flybase-zoom-reset").addEventListener("click", resetCamera);
    toolbar.querySelector(".flybase-advanced-toggle").addEventListener("click", () => {
      advancedOpen = !advancedOpen;
      setupDocument();
      renderToolbar();
      scheduleNativeLayoutSync();
    });
    document.addEventListener("pointerdown", (event) => {
      if (!subsetPanelOpen) return;
      const subsetControl = toolbar.querySelector(".flybase-subset-control");
      if (subsetControl && !subsetControl.contains(event.target)) {
        subsetPanelOpen = false;
        renderToolbar();
      }
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && subsetPanelOpen) {
        subsetPanelOpen = false;
        renderToolbar();
      }
    });
    return toolbar;
  }

  function addOptions(select, fieldList) {
    fieldList.forEach((field) => {
      const option = document.createElement("option");
      option.value = field;
      option.textContent = fieldLabel(field);
      select.appendChild(option);
    });
  }

  function renderToolbar() {
    if (!minimalRendererEnabled || minimalFallback) return;
    ensureToolbar();
    const stainFields = availableStainFields();
    const subsetFields = availableSubsetFields();
    if (!stainFields.includes(activeStainField)) {
      activeStainField = stainFields.includes(defaultColor) ? defaultColor : stainFields[0] || "";
    }
    if (!subsetFields.includes(activeSubsetField)) {
      activeSubsetField = subsetFields.includes("sex") ? "sex" : subsetFields[0] || "";
      subsetStateField = null;
    }
    syncEditorFromDraft(false);

    const stainSelect = toolbar.querySelector("#flybase-stain-select");
    const stainSignature = JSON.stringify(stainFields);
    if (stainSelect.dataset.signature !== stainSignature) {
      stainSelect.textContent = "";
      addOptions(stainSelect, stainFields);
      stainSelect.dataset.signature = stainSignature;
    }
    stainSelect.value = activeStainField;

    const subsetSelect = toolbar.querySelector("#flybase-subset-field");
    const subsetSignature = JSON.stringify(subsetFields);
    if (subsetSelect.dataset.signature !== subsetSignature) {
      subsetSelect.textContent = "";
      addOptions(subsetSelect, subsetFields);
      subsetSelect.dataset.signature = subsetSignature;
    }
    subsetSelect.value = activeSubsetField;

    toolbar.classList.toggle("flybase-subset-open", subsetPanelOpen);
    toolbar.querySelector("#flybase-subset-mode").value = subsetMode;
    const advancedToggle = toolbar.querySelector(".flybase-advanced-toggle");
    const labelToggle = toolbar.querySelector(".flybase-label-toggle");
    const activeLabelField = labelField();
    labelToggle.disabled = !activeLabelField;
    labelToggle.textContent = labelsEnabled ? "Hide labels" : "Labels";
    labelToggle.setAttribute("aria-pressed", String(labelsEnabled));
    labelToggle.title = activeLabelField
      ? `${labelsEnabled ? "Hide" : "Show"} ${fieldLabel(activeLabelField)} labels`
      : "Cell type labels are unavailable";
    advancedToggle.hidden = !advancedDrawerEnabled;
    advancedToggle.textContent = advancedOpen ? "Close full viewer" : "Full viewer";
    advancedToggle.title = advancedOpen
      ? "Back to the fast metadata explorer"
      : "Open the full CELLxGENE viewer: search genes, switch embeddings, run differential expression";
    advancedToggle.setAttribute("aria-pressed", String(advancedOpen));
    const toolbarHint = toolbar.querySelector(".flybase-toolbar-hint");
    if (toolbarHint) toolbarHint.hidden = advancedOpen || !advancedDrawerEnabled;
    renderSubsetChips();
    renderSubsetPanel();
    updateDirtyState();
  }

  function renderSubsetChips() {
    const chipHost = toolbar.querySelector(".flybase-subset-chips");
    chipHost.textContent = "";
    draftFilters.forEach((filter, field) => {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "flybase-subset-chip";
      chip.textContent = filterDescription(field, filter);
      chip.title = "Remove filter";
      chip.addEventListener("click", () => {
        draftFilters.delete(field);
        if (field === activeSubsetField) subsetStateField = null;
        syncEditorFromDraft(true);
        updateDirtyState();
        renderToolbar();
      });
      chipHost.appendChild(chip);
    });
  }

  function renderSubsetPanel() {
    if (!toolbar) return;
    syncEditorFromDraft(false);
    const values = valuesForField(activeSubsetField);
    const query = subsetSearch.trim().toLowerCase();
    const filteredValues = values.filter((value) => !query || valueLabel(value).toLowerCase().includes(query));
    const summary = toolbar.querySelector(".flybase-subset-summary");
    const valueHost = toolbar.querySelector(".flybase-subset-values");
    const status = toolbar.querySelector(".flybase-subset-status");
    const searchInput = toolbar.querySelector(".flybase-subset-search");
    searchInput.value = subsetSearch;
    summary.textContent = summaryForActiveField();
    summary.setAttribute("aria-expanded", String(subsetPanelOpen));
    valueHost.textContent = "";
    filteredValues.forEach((value) => {
      const label = document.createElement("label");
      label.className = "flybase-subset-option";
      const input = document.createElement("input");
      input.type = "checkbox";
      input.checked = subsetChosen.has(value);
      input.addEventListener("change", () => {
        if (input.checked) subsetChosen.add(value);
        else subsetChosen.delete(value);
        updateDraftFromEditor();
      });
      const text = document.createElement("span");
      text.textContent = valueLabel(value);
      label.append(input, text);
      valueHost.appendChild(label);
    });
    const pending = dirtyFilters ? "pending" : "applied";
    status.textContent = values.length
      ? `${summaryForActiveField()} for ${fieldLabel(activeSubsetField)}; ${draftFilters.size} filter${draftFilters.size === 1 ? "" : "s"} ${pending}`
      : schema
        ? "No values for this field"
        : "Metadata values loading";
  }

  function compileShader(type, source) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
      const message = gl.getShaderInfoLog(shader) || "unknown shader compile error";
      gl.deleteShader(shader);
      throw new Error(message);
    }
    return shader;
  }

  function initGl() {
    if (gl || !canvas) return !!gl;
    gl = canvas.getContext("webgl", {
      alpha: false,
      antialias: false,
      depth: false,
      preserveDrawingBuffer: false,
      stencil: false,
    });
    if (!gl) {
      loadError = "WebGL is unavailable in this browser";
      setStatus(loadError);
      return false;
    }
    const vertexSource = `
      attribute vec2 a_position;
      attribute vec4 a_color;
      uniform vec2 u_fit;
      uniform float u_zoom;
      uniform vec2 u_pan;
      uniform float u_pointSize;
      varying vec4 v_color;
      void main() {
        vec2 centered = a_position - vec2(0.5, 0.5);
        vec2 clip = vec2(centered.x * u_fit.x, -centered.y * u_fit.y) * u_zoom + u_pan;
        gl_Position = vec4(clip, 0.0, 1.0);
        gl_PointSize = u_pointSize;
        v_color = a_color;
      }
    `;
    const fragmentSource = `
      precision mediump float;
      varying vec4 v_color;
      void main() {
        vec2 delta = gl_PointCoord - vec2(0.5, 0.5);
        float dist2 = dot(delta, delta);
        if (dist2 > 0.25) discard;
        // Soft feathered edge: alpha ramps from 1.0 at centre to 0.0 at the
        // circle boundary.  Combined with standard alpha blending, overlapping
        // points in dense clusters naturally saturate into solid colour while
        // isolated points stay semi-transparent and crisp.
        float edge = 1.0 - smoothstep(0.12, 0.25, dist2);
        gl_FragColor = vec4(v_color.rgb, v_color.a * edge * 0.50);
      }
    `;
    const vertexShader = compileShader(gl.VERTEX_SHADER, vertexSource);
    const fragmentShader = compileShader(gl.FRAGMENT_SHADER, fragmentSource);
    glProgram = gl.createProgram();
    gl.attachShader(glProgram, vertexShader);
    gl.attachShader(glProgram, fragmentShader);
    gl.linkProgram(glProgram);
    gl.deleteShader(vertexShader);
    gl.deleteShader(fragmentShader);
    if (!gl.getProgramParameter(glProgram, gl.LINK_STATUS)) {
      throw new Error(gl.getProgramInfoLog(glProgram) || "failed to link WebGL program");
    }
    posLocation = gl.getAttribLocation(glProgram, "a_position");
    colorLocation = gl.getAttribLocation(glProgram, "a_color");
    fitLocation = gl.getUniformLocation(glProgram, "u_fit");
    zoomLocation = gl.getUniformLocation(glProgram, "u_zoom");
    panLocation = gl.getUniformLocation(glProgram, "u_pan");
    pointSizeLocation = gl.getUniformLocation(glProgram, "u_pointSize");
    posBuffer = gl.createBuffer();
    colorBuffer = gl.createBuffer();
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
    gl.clearColor(0.039, 0.043, 0.051, 1);
    return true;
  }

  function resizeCanvas() {
    if (!canvas || !gl) return { width: 1, height: 1, dpr: 1 };
    const rect = canvas.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, MAX_DEVICE_PIXEL_RATIO);
    const width = Math.max(1, Math.round(rect.width * dpr));
    const height = Math.max(1, Math.round(rect.height * dpr));
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    return { width, height, dpr };
  }

  function pointSizeForCount(count, dpr) {
    if (count > 300000) return 1.35 * dpr;
    if (count > 100000) return 1.7 * dpr;
    if (count > 30000) return 2.1 * dpr;
    if (count > 5000) return 2.8 * dpr;
    return 3.7 * dpr;
  }

  function labelField() {
    // Cell-type annotation fields, in preference order. The atlas uses
    // cell_type_v2*; generic processed datasets use plain cell_type/broad/fine.
    const cellTypeFields = [
      "cell_type_v2", "cell_type_v2_broad", "cell_type_v2_fine",
      "cell_type", "cell_type_broad", "cell_type_fine",
    ];
    if (cellTypeFields.includes(activeStainField) && fields.has(activeStainField)) {
      return activeStainField;
    }
    return cellTypeFields.find((field) => fields.has(field)) || "";
  }

  function buildLabelCentroids(labelMeta, labelSums) {
    if (!labelMeta || !labelSums) return [];
    const labels = [];
    labelMeta.categories.forEach((category, index) => {
      const count = labelSums.counts[index];
      if (!count) return;
      labels.push({
        label: valueLabel(category),
        x: labelSums.sumX[index] / count,
        y: labelSums.sumY[index] / count,
        count,
      });
    });
    labels.sort((a, b) => b.count - a.count || a.label.localeCompare(b.label));
    return labels;
  }

  function positionLabels() {
    if (!labelLayer || !canvas || !labelsEnabled || !labelCentroids.length) return;
    const rect = canvas.getBoundingClientRect();
    const minDim = Math.min(rect.width, rect.height);
    const fitX = (2 * minDim * 0.92) / rect.width;
    const fitY = (2 * minDim * 0.92) / rect.height;
    const nodes = Array.from(labelLayer.children);
    nodes.forEach((node, index) => {
      const item = labelCentroids[index];
      if (!item) {
        node.hidden = true;
        return;
      }
      const clipX = ((item.x - 0.5) * fitX) * camera.zoom + camera.panX;
      const clipY = (-(item.y - 0.5) * fitY) * camera.zoom + camera.panY;
      const screenX = ((clipX + 1) / 2) * rect.width;
      const screenY = ((1 - clipY) / 2) * rect.height;
      const outside = screenX < -80 || screenX > rect.width + 80 || screenY < -40 || screenY > rect.height + 40;
      node.hidden = outside;
      node.style.transform = `translate(${Math.round(screenX)}px, ${Math.round(screenY)}px) translate(-50%, -50%)`;
    });
  }

  function renderLabels() {
    if (!labelLayer) return;
    labelLayer.textContent = "";
    labelLayer.hidden = !labelsEnabled || !labelCentroids.length;
    if (labelLayer.hidden) return;
    const fragment = document.createDocumentFragment();
    labelCentroids.forEach((item) => {
      const label = document.createElement("div");
      label.className = "flybase-cell-label";
      label.textContent = item.label;
      label.title = `${item.label}: ${formatCount(item.count)} visible cells`;
      fragment.appendChild(label);
    });
    labelLayer.appendChild(fragment);
    positionLabels();
  }

  function draw() {
    renderScheduled = false;
    if (!gl || !glProgram || !renderPositions || !renderColors) return;
    const { width, height, dpr } = resizeCanvas();
    const minDim = Math.min(width, height);
    gl.viewport(0, 0, width, height);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.useProgram(glProgram);
    gl.uniform2f(fitLocation, (2 * minDim * 0.92) / width, (2 * minDim * 0.92) / height);
    gl.uniform1f(zoomLocation, camera.zoom);
    gl.uniform2f(panLocation, camera.panX, camera.panY);
    gl.uniform1f(pointSizeLocation, pointSizeForCount(visibleCount, dpr));
    gl.bindBuffer(gl.ARRAY_BUFFER, posBuffer);
    gl.enableVertexAttribArray(posLocation);
    gl.vertexAttribPointer(posLocation, 2, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ARRAY_BUFFER, colorBuffer);
    gl.enableVertexAttribArray(colorLocation);
    gl.vertexAttribPointer(colorLocation, 4, gl.UNSIGNED_BYTE, true, 0, 0);
    gl.drawArrays(gl.POINTS, 0, visibleCount);
    positionLabels();
  }

  function scheduleDraw() {
    if (renderScheduled) return;
    renderScheduled = true;
    window.requestAnimationFrame(draw);
  }

  function buildFilterPredicates() {
    const predicates = [];
    appliedFilters.forEach((filter, field) => {
      const meta = fields.get(field);
      if (!meta) return;
      const selected = new Uint8Array(meta.categories.length);
      meta.categories.forEach((value, index) => {
        selected[index] = filter.values.has(value) ? 1 : 0;
      });
      predicates.push({ mode: filter.mode, selected, codes: meta.codes });
    });
    return predicates;
  }

  function passesPredicates(index, predicates) {
    for (const predicate of predicates) {
      const code = predicate.codes[index];
      const selected = code !== MISSING_CODE && predicate.selected[code] === 1;
      if (predicate.mode === "include" && !selected) return false;
      if (predicate.mode === "exclude" && selected) return false;
    }
    return true;
  }

  function rebuildRenderBuffers() {
    if (minimalFallback || !xy || !schema || !initGl()) return;
    const stainMeta = fields.get(activeStainField) || fields.values().next().value;
    if (!stainMeta) return;
    const predicates = buildFilterPredicates();
    const activeLabelField = labelField();
    const labelMeta = activeLabelField ? fields.get(activeLabelField) : null;
    const labelSums = labelMeta
      ? {
          sumX: new Float64Array(labelMeta.categories.length),
          sumY: new Float64Array(labelMeta.categories.length),
          counts: new Uint32Array(labelMeta.categories.length),
        }
      : null;
    let count = 0;
    for (let i = 0; i < nObs; i += 1) {
      if (passesPredicates(i, predicates)) count += 1;
    }
    const positions = new Float32Array(count * 2);
    const colors = new Uint8Array(count * 4);
    let offset = 0;
    for (let i = 0; i < nObs; i += 1) {
      if (!passesPredicates(i, predicates)) continue;
      positions[offset * 2] = xy[i * 2];
      positions[offset * 2 + 1] = xy[i * 2 + 1];
      const code = stainMeta.codes[i];
      const color = code === MISSING_CODE
        ? [135, 143, 151, 120]
        : (stainMeta.colors[code] || parseColor("", code));
      if (highlightActive && selectedIndices.size > 0 && !selectedIndices.has(i)) {
        // Desaturate unselected cells
        const gray = Math.round(color[0] * 0.21 + color[1] * 0.72 + color[2] * 0.07);
        colors[offset * 4] = Math.round(gray * 0.7 + 15);
        colors[offset * 4 + 1] = Math.round(gray * 0.7 + 15);
        colors[offset * 4 + 2] = Math.round(gray * 0.7 + 15);
        colors[offset * 4 + 3] = 100;
      } else {
        colors[offset * 4] = color[0];
        colors[offset * 4 + 1] = color[1];
        colors[offset * 4 + 2] = color[2];
        colors[offset * 4 + 3] = color[3];
      }
      if (labelMeta && labelSums) {
        const labelCode = labelMeta.codes[i];
        if (labelCode !== MISSING_CODE) {
          labelSums.sumX[labelCode] += xy[i * 2];
          labelSums.sumY[labelCode] += xy[i * 2 + 1];
          labelSums.counts[labelCode] += 1;
        }
      }
      offset += 1;
    }
    visibleCount = count;
    labelCentroids = buildLabelCentroids(labelMeta, labelSums);
    renderPositions = positions;
    renderColors = colors;
    gl.bindBuffer(gl.ARRAY_BUFFER, posBuffer);
    gl.bufferData(gl.ARRAY_BUFFER, renderPositions, gl.STATIC_DRAW);
    gl.bindBuffer(gl.ARRAY_BUFFER, colorBuffer);
    gl.bufferData(gl.ARRAY_BUFFER, renderColors, gl.STATIC_DRAW);
    setStatus(
      `${formatCount(visibleCount)} of ${formatCount(nObs)} cells - stained by ${fieldLabel(activeStainField)}`
    );
    renderLabels();
    scheduleDraw();
    emitMapContext();
  }

  function resetCamera() {
    camera.zoom = 1;
    camera.panX = 0;
    camera.panY = 0;
    positionLabels();
    scheduleDraw();
    emitMapContext();
  }

  function zoomAtClip(factor, anchor = { x: 0, y: 0 }) {
    const oldZoom = camera.zoom;
    const nextZoom = Math.max(0.35, Math.min(40, oldZoom * factor));
    camera.panX = anchor.x - (anchor.x - camera.panX) * (nextZoom / oldZoom);
    camera.panY = anchor.y - (anchor.y - camera.panY) * (nextZoom / oldZoom);
    camera.zoom = nextZoom;
    scheduleDraw();
    emitMapContext();
  }

  // ---- cell selection helpers ----

  function clearSelection() {
    selectedIndices = new Set();
    highlightActive = false;
    if (selectBox) selectBox.style.display = "none";
    emitCellSelection();
    scheduleDraw();
  }

  function emitCellSelection() {
    if (!window.parent || window.parent === window) return;
    if (selectedIndices.size === 0) {
      window.parent.postMessage({ type: "flybase-cells-cleared" }, window.location.origin);
      return;
    }
    // Build cell-type summary from the selected cells using the active label/stain field
    const labelMeta = fields.get(activeStainField);
    const summary = {};
    if (labelMeta) {
      for (const idx of selectedIndices) {
        const code = labelMeta.codes[idx];
        if (code !== MISSING_CODE) {
          const cat = labelMeta.categories[code];
          summary[cat] = (summary[cat] || 0) + 1;
        }
      }
    }
    const topTypes = Object.entries(summary)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 10)
      .map(([name, count]) => ({ name, count }));
    window.parent.postMessage({
      type: "flybase-cells-selected",
      selection: {
        total_selected: selectedIndices.size,
        total_visible: visibleCount,
        cell_types: topTypes,
      },
    }, window.location.origin);
  }

  function zoomToSelection() {
    if (!xy || !selectedIndices.size || !canvas) return;
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const idx of selectedIndices) {
      minX = Math.min(minX, xy[idx * 2]);
      minY = Math.min(minY, xy[idx * 2 + 1]);
      maxX = Math.max(maxX, xy[idx * 2]);
      maxY = Math.max(maxY, xy[idx * 2 + 1]);
    }
    const rect = canvas.getBoundingClientRect();
    const minDim = Math.min(rect.width, rect.height);
    const fitX = (2 * minDim * 0.92) / rect.width;
    const fitY = (2 * minDim * 0.92) / rect.height;
    const pad = 0.1;
    const rangeX = (maxX - minX) || 0.01;
    const rangeY = (maxY - minY) || 0.01;
    const centerX = (minX + maxX) / 2;
    const centerY = (minY + maxY) / 2;
    camera.zoom = Math.max(0.35, Math.min(40, Math.min(1 / (rangeX + pad), 1 / (rangeY + pad)) * 0.85));
    camera.panX = -(centerX - 0.5) * fitX * camera.zoom;
    camera.panY = -(centerY - 0.5) * fitY * camera.zoom;
    scheduleDraw();
    emitMapContext();
  }

  function findCellsInBox(x1, y1, x2, y2) {
    if (!canvas || !xy || !nObs) return new Set();
    const rect = canvas.getBoundingClientRect();
    const minDim = Math.min(rect.width, rect.height);
    const fitX = (2 * minDim * 0.92) / rect.width;
    const fitY = (2 * minDim * 0.92) / rect.height;
    const left = Math.min(x1, x2), right = Math.max(x1, x2);
    const top = Math.min(y1, y2), bottom = Math.max(y1, y2);
    const screenToDataX = (sx) => ((sx - rect.left) / rect.width * 2 - 1 - camera.panX) / (camera.zoom * fitX) + 0.5;
    const screenToDataY = (sy) => 0.5 - (((1 - (sy - rect.top) / rect.height * 2) - camera.panY) / (camera.zoom * fitY));
    const dataLeft = screenToDataX(left), dataRight = screenToDataX(right);
    const dataTop = screenToDataY(top), dataBottom = screenToDataY(bottom);
    const predicates = buildFilterPredicates();
    const result = new Set();
    for (let i = 0; i < nObs; i += 1) {
      if (!passesPredicates(i, predicates)) continue;
      const x = xy[i * 2], y = xy[i * 2 + 1];
      if (x >= dataLeft && x <= dataRight && y >= dataTop && y <= dataBottom) result.add(i);
    }
    return result;
  }

  // ---- canvas interaction ----

  function clipPointFromEvent(event) {
    const rect = canvas.getBoundingClientRect();
    return {
      x: ((event.clientX - rect.left) / rect.width) * 2 - 1,
      y: -(((event.clientY - rect.top) / rect.height) * 2 - 1),
    };
  }

  function installCanvasHandlers() {
    if (!canvas) return;
    canvas.addEventListener("pointerdown", (event) => {
      if (event.shiftKey) {
        // Shift+drag = box selection
        isSelecting = true;
        if (selectBox) {
          selectBox.style.display = "block";
          selectBox.style.left = event.clientX + "px";
          selectBox.style.top = event.clientY + "px";
          selectBox.style.width = "0px";
          selectBox.style.height = "0px";
        }
        selectBoxStart = { x: event.clientX, y: event.clientY };
        canvas.setPointerCapture(event.pointerId);
        return;
      }
      dragging = true;
      dragX = event.clientX;
      dragY = event.clientY;
      canvas.setPointerCapture(event.pointerId);
    });
    canvas.addEventListener("pointermove", (event) => {
      if (isSelecting && selectBoxStart) {
        if (selectBox) {
          const left = Math.min(event.clientX, selectBoxStart.x);
          const top = Math.min(event.clientY, selectBoxStart.y);
          const w = Math.abs(event.clientX - selectBoxStart.x);
          const h = Math.abs(event.clientY - selectBoxStart.y);
          selectBox.style.left = left + "px";
          selectBox.style.top = top + "px";
          selectBox.style.width = w + "px";
          selectBox.style.height = h + "px";
        }
        return;
      }
      if (!dragging) {
        emitHover(event);
        return;
      }
      const rect = canvas.getBoundingClientRect();
      const dx = event.clientX - dragX;
      const dy = event.clientY - dragY;
      dragX = event.clientX;
      dragY = event.clientY;
      camera.panX += (2 * dx) / rect.width;
      camera.panY -= (2 * dy) / rect.height;
      scheduleDraw();
    });
    canvas.addEventListener("pointerup", (event) => {
      if (isSelecting && selectBoxStart) {
        isSelecting = false;
        if (selectBox) selectBox.style.display = "none";
        const cells = findCellsInBox(selectBoxStart.x, selectBoxStart.y, event.clientX, event.clientY);
        if (cells.size > 0) {
          selectedIndices = cells;
          highlightActive = true;
        } else {
          selectedIndices = new Set();
          highlightActive = false;
        }
        selectBoxStart = null;
        emitCellSelection();
        rebuildRenderBuffers();
      } else {
        dragging = false;
      }
      try {
        canvas.releasePointerCapture(event.pointerId);
      } catch (_) {
        /* pointer capture may already be released */
      }
    });
    canvas.addEventListener("pointercancel", () => {
      dragging = false;
      isSelecting = false;
      selectBoxStart = null;
      if (selectBox) selectBox.style.display = "none";
    });
    canvas.addEventListener("wheel", (event) => {
      event.preventDefault();
      const mouse = clipPointFromEvent(event);
      zoomAtClip(Math.exp(-event.deltaY * 0.0012), mouse);
    }, { passive: false });
    canvas.addEventListener("click", (event) => {
      // Ignore clicks that end a selection
      if (selectBoxStart) return;
      const result = findNearestDataPoint(event);
      if (!result || result.screenDist > 12) {
        pinnedCell = null;
        clearSelection();
        if (tooltip) tooltip.style.display = "none";
        return;
      }
      if (pinnedCell && pinnedCell.index === result.index) {
        pinnedCell = null;
        updateTooltip(event, result.index, false);
      } else {
        pinnedCell = { index: result.index };
        updateTooltip(event, result.index, true);
      }
    });
    canvas.addEventListener("dblclick", resetCamera);
    window.addEventListener("resize", scheduleDraw);
    window.addEventListener("keydown", (event) => {
      if (event.key === "Escape") clearSelection();
    });
  }

  function showFallbackBanner(message) {
    let banner = document.querySelector(".flybase-fallback-banner");
    if (!banner) {
      banner = document.createElement("div");
      banner.className = "flybase-fallback-banner";
      banner.setAttribute("role", "status");
      (document.body || document.documentElement).appendChild(banner);
    }
    banner.textContent = message;
    window.setTimeout(() => {
      if (banner && banner.parentNode) banner.parentNode.removeChild(banner);
    }, 9000);
  }

  // Drop out of the custom minimal renderer and hand the screen back to native
  // CELLxGENE. Idempotent. Called when the sidecar cannot be loaded.
  function enterNativeFallback(reason) {
    if (minimalFallback) return;
    minimalFallback = true;
    if (portalObserver) {
      portalObserver.disconnect();
      portalObserver = null;
    }
    // Restore every portal we may have already suppressed before the failure.
    document.querySelectorAll('[data-flybase-suppressed="true"]').forEach((node) => {
      delete node.dataset.flybaseSuppressed;
      node.removeAttribute("aria-hidden");
      if ("inert" in node) node.inert = false;
    });
    if (host && host.parentNode) host.parentNode.removeChild(host);
    host = canvas = labelLayer = statusNode = null;
    if (toolbar && toolbar.parentNode) toolbar.parentNode.removeChild(toolbar);
    toolbar = null;
    setupDocument();
    showFallbackBanner(
      `Fast explorer unavailable (${reason}); using the full CELLxGENE viewer.`
    );
    // The native viewer is now visible — make sure it opens on the right layout.
    nativeLayoutAttempts = 0;
    scheduleNativeLayoutSync();
  }

  async function loadMinimalData() {
    if (loadPromise) return loadPromise;
    loadPromise = (async () => {
      ensureHost();
      setStatus("Loading UMAP metadata");
      schema = await fetchJson("minimal_schema.json");
      nObs = Number(schema.nObs || 0);
      const embeddingName = schema.embeddings && schema.embeddings[minimalDefaultEmbedding]
        ? minimalDefaultEmbedding
        : schema.defaultEmbedding;
      const embedding = schema.embeddings && schema.embeddings[embeddingName];
      if (!nObs || !embedding || !embedding.file) {
        throw new Error("minimal_schema.json is missing nObs or embedding metadata");
      }
      xy = new Float32Array(await fetchBuffer(embedding.file));
      if (xy.length !== nObs * 2) {
        throw new Error(`UMAP array has ${xy.length} values, expected ${nObs * 2}`);
      }
      const requiredFields = Array.from(new Set([
        ...(schema.stainFields || []),
        ...(schema.subsetFields || []),
        ...configuredStainFields,
        ...configuredSubsetFields,
      ])).filter((field) => schema.fields && schema.fields[field]);
      await Promise.all(requiredFields.map(async (field) => {
        const meta = schema.fields[field];
        const codes = new Uint16Array(await fetchBuffer(meta.codeFile));
        if (codes.length !== nObs) {
          throw new Error(`${meta.codeFile} has ${codes.length} codes, expected ${nObs}`);
        }
        const categories = (meta.categories || []).map((value) => String(value));
        fields.set(field, {
          label: meta.label || fieldLabel(field),
          categories,
          counts: meta.counts || [],
          colors: (meta.colors || []).map(parseColor),
          codes,
        });
      }));
      const stainFields = availableStainFields();
      const subsetFields = availableSubsetFields();
      activeStainField = stainFields.includes(defaultColor) ? defaultColor : stainFields[0] || "";
      activeSubsetField = subsetFields.includes("sex") ? "sex" : subsetFields[0] || "";
      syncEditorFromDraft(true);
      setupDocument();
      renderToolbar();
      rebuildRenderBuffers();
    })().catch((error) => {
      loadError = error && error.message ? error.message : String(error);
      // Fall back to the native CELLxGENE viewer: tear down the custom canvas /
      // toolbar and un-suppress native portals so the collaborator keeps a fully
      // working UI (gene search, differential expression, embedding switching).
      enterNativeFallback(loadError);
      throw error;
    });
    return loadPromise;
  }

  function scheduleNativeLayoutSync() {
    if (nativeLayoutAttempts > 40) return;
    clickDefaultLayout();
    window.setTimeout(scheduleNativeLayoutSync, 500);
  }

  function boot() {
    window.addEventListener("message", handleAssistantAction);
    setupDocument();
    observeNativePortals();
    if (!minimalRendererEnabled) {
      scheduleNativeLayoutSync();
      return;
    }
    ensureHost();
    ensureToolbar();
    renderToolbar();
    loadMinimalData();
    scheduleNativeLayoutSync();
  }

  boot();
})();
