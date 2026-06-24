(function flybaseMinimalUi() {
  "use strict";

  const cfg = window.FLYBASE_SLEEK || {};
  const GENE_VALUE = "__flybase_gene_expression__";
  const defaultColor = cfg.defaultColor || "cell_type_v2";
  const defaultLayout = cfg.defaultLayout || "X_umap";
  const uiProfile = cfg.uiProfile || "minimal";
  const geneStainEnabled = cfg.geneStainEnabled !== false;
  const advancedDrawerEnabled = cfg.advancedDrawerEnabled !== false;
  const stainFields = cfg.stainFields || [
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
  const subsetFields = cfg.subsetFields || [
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

  let pending = false;
  let schemaRequested = false;
  let schemaReady = false;
  let schemaColumns = new Map();
  let defaultColorApplied = false;
  let defaultLayoutApplied = false;
  let activeStainKind = "metadata";
  let activeStainField = defaultColor;
  let activeSubsetField = "sex";
  let subsetMode = "include";
  let subsetChosen = new Set();
  let subsetStateField = null;
  let subsetPanelOpen = false;
  let subsetSearch = "";
  let activeFilters = new Map();
  let nativeFilterFields = new Set();
  let nativeApplyTimer = null;
  let nativeApplyAttempts = 0;
  let pendingHardSubset = false;
  let hardSubsetTimer = null;
  let geneQuery = "";
  let advancedOpen = false;
  let graphMode = "zoom";
  let graphModeApplied = false;

  function setupDocument() {
    document.documentElement.classList.add("flybase-sleek");
    document.documentElement.classList.toggle("flybase-ui-minimal", uiProfile === "minimal");
    document.documentElement.classList.toggle("flybase-advanced-open", advancedOpen);
    if (document.body) {
      document.body.classList.add("flybase-sleek");
      document.body.classList.toggle("flybase-ui-minimal", uiProfile === "minimal");
      document.body.classList.toggle("flybase-advanced-open", advancedOpen);
    }
  }

  function requestSchema() {
    if (schemaRequested) return;
    schemaRequested = true;
    fetch("/api/v0.2/schema")
      .then((response) => response.json())
      .then((payload) => {
        const columns =
          payload &&
          payload.schema &&
          payload.schema.annotations &&
          payload.schema.annotations.obs &&
          payload.schema.annotations.obs.columns;
        if (!Array.isArray(columns)) return;
        schemaColumns = new Map(
          columns
            .filter((column) => column.type === "categorical" && Array.isArray(column.categories))
            .map((column) => [
              column.name,
              column.categories.map((value) => String(value)),
            ])
        );
        schemaReady = true;
        scheduleSync();
      })
      .catch(() => {
        schemaReady = true;
        scheduleSync();
      });
  }

  function cssEscape(value) {
    if (window.CSS && typeof window.CSS.escape === "function") {
      return window.CSS.escape(value);
    }
    return String(value).replace(/["\\]/g, "\\$&");
  }

  function categoryNodes() {
    const labels = Array.from(document.querySelectorAll('[data-testid$=":category-label"]'));
    const nodes = [];
    labels.forEach((label) => {
      const testid = label.getAttribute("data-testid") || "";
      const field = testid.slice(0, -":category-label".length);
      let node = label.parentElement;
      while (node && node !== document.body) {
        if (
          node.querySelector(`[data-testid="${cssEscape(field + ":category-expand")}"]`) &&
          node.querySelector(`[data-testid="${cssEscape("colorby-" + field)}"]`)
        ) {
          node.dataset.flybaseField = field;
          nodes.push(node);
          return;
        }
        node = node.parentElement;
      }
    });
    return Array.from(new Set(nodes));
  }

  function fieldFromCategory(node) {
    if (node.dataset.flybaseField) return node.dataset.flybaseField;
    const label = node.querySelector('[data-testid$=":category-label"]');
    if (label) return label.textContent.trim();
    const testid = node.getAttribute("data-testid") || "";
    return testid.startsWith("category-") ? testid.slice("category-".length) : "";
  }

  function categoryByField(field) {
    return categoryNodes().find((node) => fieldFromCategory(node) === field);
  }

  function configuredCategoricalFields(fields) {
    if (!schemaReady || !schemaColumns.size) return fields.slice();
    return fields.filter((field) => schemaColumns.has(field));
  }

  function categoryIsExpanded(node) {
    return !!node.querySelector('[data-testclass="category-expand-is-expanded"]');
  }

  function clickCategoryHeader(node) {
    const field = fieldFromCategory(node);
    const header = node.querySelector(
      `[data-testid="${cssEscape(field + ":category-expand")}"]`
    );
    if (header) header.click();
  }

  function ensureExpanded(node) {
    if (node && !categoryIsExpanded(node)) clickCategoryHeader(node);
  }

  function ensureCollapsed(node) {
    if (node && categoryIsExpanded(node)) clickCategoryHeader(node);
  }

  function fieldLabel(field) {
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

  function colorButtonForField(field) {
    return document.querySelector(`[data-testid="${cssEscape("colorby-" + field)}"]`);
  }

  function clickColorByField(field) {
    const node = categoryByField(field);
    ensureExpanded(node);
    const button = colorButtonForField(field);
    if (!button) return false;
    if (!button.classList.contains("bp3-active")) button.click();
    return true;
  }

  function applyDefaultColor() {
    if (defaultColorApplied || activeStainKind !== "metadata") return;
    if (clickColorByField(activeStainField || defaultColor)) {
      defaultColorApplied = true;
    }
  }

  function layoutAliases(layout) {
    const raw = String(layout || "").trim();
    const compact = raw.replace(/^X_/, "");
    const spaced = compact.replace(/_/g, " ");
    return Array.from(new Set([raw, compact, spaced, compact.toUpperCase(), spaced.toUpperCase()]));
  }

  function clickDefaultLayout() {
    if (defaultLayoutApplied || !defaultLayout) return;
    const aliases = layoutAliases(defaultLayout);
    const selectors = [
      `[data-testid="${cssEscape("layout-" + defaultLayout)}"]`,
      `[data-testid="${cssEscape("layout-choice-" + defaultLayout)}"]`,
      `[data-testid="${cssEscape("layout-" + defaultLayout.replace(/^X_/, ""))}"]`,
      `[data-testid="${cssEscape("layout-choice-" + defaultLayout.replace(/^X_/, ""))}"]`,
    ];
    for (const selector of selectors) {
      const direct = document.querySelector(selector);
      if (direct) {
        direct.click();
        defaultLayoutApplied = true;
        return;
      }
    }
    const controls = Array.from(
      document.querySelectorAll('button, [role="button"], [role="menuitem"], .bp3-menu-item')
    );
    const target = controls.find((control) => {
      const text = buttonText(control).toLowerCase();
      return aliases.some((alias) => text === alias.toLowerCase());
    });
    if (target) {
      target.click();
      defaultLayoutApplied = true;
    }
  }

  function clickGraphMode() {
    const selector = graphMode === "zoom" ? '[data-testid="mode-pan-zoom"]' : '[data-testid="mode-lasso"]';
    const button = document.querySelector(selector);
    if (!button) return false;
    if (!button.classList.contains("bp3-active")) button.click();
    graphModeApplied = true;
    return true;
  }

  function applyGraphMode() {
    if (graphModeApplied && !advancedOpen) return;
    clickGraphMode();
  }

  function valueRows(node) {
    if (!node) return [];
    return Array.from(node.querySelectorAll('[data-testclass="categorical-row"]'))
      .map((row) => {
        const label = row.querySelector('[data-testclass="categorical-value"]');
        const checkbox = row.querySelector('[data-testclass="categorical-value-select"]');
        const value = label ? label.textContent.trim() : "";
        return { row, checkbox, value };
      })
      .filter((item) => item.checkbox);
  }

  function valuesForField(field) {
    const schemaValues = schemaColumns.get(field);
    if (schemaValues && schemaValues.length) return schemaValues.slice();
    const rows = valueRows(categoryByField(field));
    return rows.map((item) => item.value);
  }

  function rowsByValue(field) {
    const node = categoryByField(field);
    ensureExpanded(node);
    const map = new Map();
    valueRows(node).forEach((item) => map.set(item.value, item));
    return map;
  }

  function currentSubsetValues(field) {
    const values = valuesForField(field);
    const existing = activeFilters.get(field);
    if (existing) return new Set(existing.values);
    return new Set(values);
  }

  function ensureSubsetEditorState() {
    const fields = configuredCategoricalFields(subsetFields);
    if (!fields.includes(activeSubsetField)) activeSubsetField = fields[0] || "";
    if (subsetStateField !== activeSubsetField) {
      const filter = activeFilters.get(activeSubsetField);
      subsetMode = filter ? filter.mode : "include";
      subsetChosen = currentSubsetValues(activeSubsetField);
      subsetStateField = activeSubsetField;
      subsetSearch = "";
    }
  }

  function normalizeActiveFilter(field) {
    const values = valuesForField(field);
    const chosen = new Set(Array.from(subsetChosen).filter((value) => values.includes(value)));
    if (subsetMode === "include" && chosen.size === values.length) {
      activeFilters.delete(field);
    } else if (subsetMode === "exclude" && chosen.size === 0) {
      activeFilters.delete(field);
    } else {
      activeFilters.set(field, { mode: subsetMode, values: chosen });
    }
    nativeFilterFields.add(field);
  }

  function shownCountFor(field) {
    const values = valuesForField(field);
    const filter = activeFilters.get(field);
    if (!filter) return values.length;
    return filter.mode === "include" ? filter.values.size : values.length - filter.values.size;
  }

  function summaryForActiveField() {
    const values = valuesForField(activeSubsetField);
    if (!values.length) return schemaReady ? "No values" : "Loading";
    const selected = subsetMode === "include" ? subsetChosen.size : values.length - subsetChosen.size;
    if (selected === values.length) return `All ${values.length} values`;
    if (selected === 0) return "No values";
    return `${selected} of ${values.length} values`;
  }

  function filterDescription(field, filter) {
    const values = Array.from(filter.values).map(valueLabel);
    const shown = shownCountFor(field);
    const prefix = filter.mode === "include" ? "" : "not ";
    const shortValues = values.slice(0, 2).join(", ");
    const suffix = values.length > 2 ? ` +${values.length - 2}` : "";
    return `${fieldLabel(field)}: ${prefix}${shortValues}${suffix} (${shown} shown)`;
  }

  function applyAllNativeFilters() {
    window.clearTimeout(nativeApplyTimer);
    nativeApplyTimer = null;

    const fields = new Set([...nativeFilterFields, ...activeFilters.keys(), activeSubsetField]);
    let missingNativeRows = false;
    fields.forEach((field) => {
      const rows = rowsByValue(field);
      if (!rows.size) {
        missingNativeRows = true;
        return;
      }
      const filter = activeFilters.get(field);
      rows.forEach((item, value) => {
        const shouldCheck = !filter
          ? true
          : filter.mode === "include"
            ? filter.values.has(value)
            : !filter.values.has(value);
        if (item.checkbox.checked !== shouldCheck) item.checkbox.click();
      });
    });

    if (missingNativeRows && nativeApplyAttempts < 20) {
      nativeApplyAttempts += 1;
      nativeApplyTimer = window.setTimeout(applyAllNativeFilters, 500);
    } else {
      nativeApplyAttempts = 0;
      if (pendingHardSubset) {
        pendingHardSubset = false;
        window.clearTimeout(hardSubsetTimer);
        hardSubsetTimer = window.setTimeout(() => clickNativeSubsetWithRetry(), 350);
      }
    }
  }

  function updateActiveSubsetFilter() {
    ensureSubsetEditorState();
    normalizeActiveFilter(activeSubsetField);
    reapplyNativeSubsetFromFilters();
    scheduleSync();
  }

  function resetAllFilters() {
    configuredCategoricalFields(subsetFields).forEach((field) => nativeFilterFields.add(field));
    activeFilters.clear();
    subsetStateField = null;
    subsetPanelOpen = false;
    pendingHardSubset = false;
    window.clearTimeout(hardSubsetTimer);
    clickNativeButton("reset-subset-button");
    nativeApplyAttempts = 0;
    window.setTimeout(applyAllNativeFilters, 180);
    scheduleSync();
  }

  function nativeButton(testid) {
    return document.querySelector(`[data-testid="${cssEscape(testid)}"]`);
  }

  function buttonIsDisabled(button) {
    return (
      !button ||
      button.disabled ||
      button.getAttribute("aria-disabled") === "true" ||
      button.classList.contains("bp3-disabled")
    );
  }

  function clickNativeButton(testid) {
    const button = nativeButton(testid);
    if (buttonIsDisabled(button)) return false;
    button.click();
    return true;
  }

  function clickNativeSubsetWithRetry(attempt = 0) {
    if (!activeFilters.size) return;
    if (clickNativeButton("subset-button")) return;
    if (attempt < 16) {
      hardSubsetTimer = window.setTimeout(
        () => clickNativeSubsetWithRetry(attempt + 1),
        250
      );
    }
  }

  function reapplyNativeSubsetFromFilters() {
    window.clearTimeout(hardSubsetTimer);
    pendingHardSubset = activeFilters.size > 0;
    nativeApplyAttempts = 0;
    clickNativeButton("reset-subset-button");
    window.setTimeout(applyAllNativeFilters, 180);
  }

  function closeSubsetPanel() {
    if (!subsetPanelOpen) return;
    subsetPanelOpen = false;
    scheduleSync();
  }

  function nativeGeneInput() {
    const candidates = [
      '[data-testid="gene-search"] input',
      'input[data-testid="gene-search"]',
      'input[placeholder*="gene" i]',
      'input[aria-label*="gene" i]',
    ];
    for (const selector of candidates) {
      const input = document.querySelector(selector);
      if (input) return input;
    }
    return null;
  }

  function setNativeInputValue(input, value) {
    const descriptor = Object.getOwnPropertyDescriptor(
      window.HTMLInputElement.prototype,
      "value"
    );
    if (descriptor && descriptor.set) descriptor.set.call(input, value);
    else input.value = value;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function sendEnter(input) {
    ["keydown", "keypress", "keyup"].forEach((type) => {
      input.dispatchEvent(
        new KeyboardEvent(type, {
          bubbles: true,
          cancelable: true,
          key: "Enter",
          code: "Enter",
          keyCode: 13,
          which: 13,
        })
      );
    });
  }

  function clickGeneSuggestion(query) {
    const normalized = query.trim().toLowerCase();
    if (!normalized) return false;
    const options = Array.from(
      document.querySelectorAll('.bp3-menu-item, [role="option"], [role="menuitem"]')
    );
    const option = options.find((item) => buttonText(item).toLowerCase() === normalized);
    if (!option) return false;
    option.click();
    return true;
  }

  function applyGeneStain() {
    const query = geneQuery.trim();
    const status = document.querySelector(".flybase-gene-status");
    if (!query) {
      if (status) status.textContent = "";
      return;
    }
    const input = nativeGeneInput();
    if (!input) {
      if (status) status.textContent = "Gene search is still loading";
      scheduleSync();
      return;
    }
    activeStainKind = "gene";
    input.focus();
    setNativeInputValue(input, query);
    sendEnter(input);
    window.setTimeout(() => {
      if (!clickGeneSuggestion(query)) sendEnter(input);
    }, 180);
    if (status) status.textContent = query;
  }

  function addOptions(select, fields) {
    fields.forEach((field) => {
      const option = document.createElement("option");
      option.value = field;
      option.textContent = fieldLabel(field);
      select.appendChild(option);
    });
  }

  function ensureToolbar() {
    let toolbar = document.querySelector(".flybase-minimal-toolbar");
    if (toolbar) return toolbar;

    toolbar = document.createElement("div");
    toolbar.className = "flybase-minimal-toolbar";
    toolbar.innerHTML = [
      '<div class="flybase-control flybase-stain-control">',
      '<label for="flybase-stain-select">Stain by</label>',
      '<select id="flybase-stain-select"></select>',
      '<form class="flybase-gene-form">',
      '<input class="flybase-gene-input" type="search" spellcheck="false" placeholder="Gene symbol">',
      '<button type="submit">Apply</button>',
      '<span class="flybase-gene-status"></span>',
      "</form>",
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
      '<button type="button" class="flybase-subset-reset">Reset</button>',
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
      '<div class="flybase-mode-control" role="group" aria-label="UMAP interaction mode">',
      '<button type="button" data-mode="zoom" title="Drag to pan, scroll to zoom">Navigate</button>',
      '<button type="button" data-mode="select" title="Lasso or brush cells">Select</button>',
      "</div>",
      '<button type="button" class="flybase-advanced-toggle" aria-pressed="false">Tools</button>',
    ].join("");
    document.body.appendChild(toolbar);

    toolbar.querySelector("#flybase-stain-select").addEventListener("change", (event) => {
      if (event.target.value === GENE_VALUE) {
        activeStainKind = "gene";
      } else {
        activeStainKind = "metadata";
        activeStainField = event.target.value;
        defaultColorApplied = false;
        clickColorByField(activeStainField);
      }
      scheduleSync();
    });
    toolbar.querySelector(".flybase-gene-form").addEventListener("submit", (event) => {
      event.preventDefault();
      applyGeneStain();
    });
    toolbar.querySelector(".flybase-gene-input").addEventListener("input", (event) => {
      geneQuery = event.target.value;
    });
    toolbar.querySelector("#flybase-subset-field").addEventListener("change", (event) => {
      activeSubsetField = event.target.value;
      subsetStateField = null;
      subsetPanelOpen = true;
      scheduleSync();
    });
    toolbar.querySelector("#flybase-subset-mode").addEventListener("change", (event) => {
      const values = valuesForField(activeSubsetField);
      const currentShown = subsetMode === "include"
        ? new Set(subsetChosen)
        : new Set(values.filter((value) => !subsetChosen.has(value)));
      subsetMode = event.target.value;
      subsetChosen = subsetMode === "include"
        ? currentShown
        : new Set(values.filter((value) => !currentShown.has(value)));
      updateActiveSubsetFilter();
    });
    toolbar.querySelector(".flybase-subset-summary").addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      subsetPanelOpen = !subsetPanelOpen;
      scheduleSync();
    });
    toolbar.querySelector(".flybase-subset-reset").addEventListener("click", resetAllFilters);
    toolbar.querySelector(".flybase-subset-search").addEventListener("input", (event) => {
      subsetSearch = event.target.value;
      renderSubsetPanel();
    });
    toolbar.querySelector('[data-action="all"]').addEventListener("click", () => {
      subsetChosen = new Set(valuesForField(activeSubsetField));
      updateActiveSubsetFilter();
    });
    toolbar.querySelector('[data-action="clear"]').addEventListener("click", () => {
      subsetChosen = new Set();
      updateActiveSubsetFilter();
    });
    toolbar.querySelectorAll(".flybase-mode-control [data-mode]").forEach((button) => {
      button.addEventListener("click", () => {
        graphMode = button.dataset.mode;
        graphModeApplied = false;
        applyGraphMode();
        renderToolbar();
      });
    });
    toolbar.querySelector(".flybase-advanced-toggle").addEventListener("click", () => {
      advancedOpen = !advancedOpen;
      setupDocument();
      renderToolbar();
    });
    document.addEventListener("pointerdown", (event) => {
      if (!subsetPanelOpen) return;
      const subsetControl = toolbar.querySelector(".flybase-subset-control");
      if (subsetControl && !subsetControl.contains(event.target)) closeSubsetPanel();
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") closeSubsetPanel();
    });
    return toolbar;
  }

  function renderToolbar() {
    const toolbar = ensureToolbar();
    const stainSelect = toolbar.querySelector("#flybase-stain-select");
    const subsetSelect = toolbar.querySelector("#flybase-subset-field");
    const visibleStainFields = configuredCategoricalFields(stainFields);
    const visibleSubsetFields = configuredCategoricalFields(subsetFields);

    if (!visibleStainFields.includes(activeStainField)) {
      activeStainField = visibleStainFields.includes(defaultColor)
        ? defaultColor
        : visibleStainFields[0] || "";
    }
    if (!visibleSubsetFields.includes(activeSubsetField)) {
      activeSubsetField = visibleSubsetFields.includes("sex") ? "sex" : visibleSubsetFields[0] || "";
      subsetStateField = null;
    }

    const stainSignature = JSON.stringify({
      fields: visibleStainFields,
      geneStainEnabled,
      activeStainKind,
      activeStainField,
    });
    if (stainSelect.dataset.signature !== stainSignature) {
      stainSelect.textContent = "";
      addOptions(stainSelect, visibleStainFields);
      if (geneStainEnabled) {
        const option = document.createElement("option");
        option.value = GENE_VALUE;
        option.textContent = "Gene expression";
        stainSelect.appendChild(option);
      }
      stainSelect.value = activeStainKind === "gene" ? GENE_VALUE : activeStainField;
      stainSelect.dataset.signature = stainSignature;
    }

    const subsetSignature = JSON.stringify({ fields: visibleSubsetFields, activeSubsetField });
    if (subsetSelect.dataset.signature !== subsetSignature) {
      subsetSelect.textContent = "";
      addOptions(subsetSelect, visibleSubsetFields);
      subsetSelect.value = activeSubsetField;
      subsetSelect.dataset.signature = subsetSignature;
    }

    ensureSubsetEditorState();
    toolbar.classList.toggle("flybase-gene-active", activeStainKind === "gene");
    toolbar.classList.toggle("flybase-subset-open", subsetPanelOpen);
    toolbar.querySelector("#flybase-subset-mode").value = subsetMode;
    toolbar.querySelector(".flybase-advanced-toggle").hidden = !advancedDrawerEnabled;
    toolbar.querySelector(".flybase-advanced-toggle").setAttribute("aria-pressed", String(advancedOpen));
    toolbar.querySelector(".flybase-advanced-toggle").textContent = advancedOpen ? "Close" : "Tools";
    toolbar.querySelectorAll(".flybase-mode-control [data-mode]").forEach((button) => {
      button.classList.toggle("flybase-active", button.dataset.mode === graphMode);
    });
    renderSubsetChips();
    renderSubsetPanel();
  }

  function renderSubsetChips() {
    const host = ensureToolbar().querySelector(".flybase-subset-chips");
    host.textContent = "";
    activeFilters.forEach((filter, field) => {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "flybase-subset-chip";
      chip.textContent = filterDescription(field, filter);
      chip.title = "Remove filter";
      chip.addEventListener("click", () => {
        activeFilters.delete(field);
        nativeFilterFields.add(field);
        if (field === activeSubsetField) subsetStateField = null;
        reapplyNativeSubsetFromFilters();
        scheduleSync();
      });
      host.appendChild(chip);
    });
  }

  function renderSubsetPanel() {
    const toolbar = ensureToolbar();
    ensureSubsetEditorState();
    const values = valuesForField(activeSubsetField);
    const query = subsetSearch.trim().toLowerCase();
    const summary = toolbar.querySelector(".flybase-subset-summary");
    const valueHost = toolbar.querySelector(".flybase-subset-values");
    const status = toolbar.querySelector(".flybase-subset-status");
    const searchInput = toolbar.querySelector(".flybase-subset-search");
    const filteredValues = values.filter(
      (value) => !query || valueLabel(value).toLowerCase().includes(query)
    );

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
        updateActiveSubsetFilter();
      });
      const text = document.createElement("span");
      text.textContent = valueLabel(value);
      label.append(input, text);
      valueHost.appendChild(label);
    });
    const shown = summaryForActiveField();
    const filterCount = activeFilters.size;
    status.textContent = values.length
      ? `${shown} for ${fieldLabel(activeSubsetField)}; ${filterCount} active filter${filterCount === 1 ? "" : "s"}`
      : schemaReady
        ? "No categorical values for this field"
        : "Metadata values loading";
  }

  function prepareNativeCategories() {
    const keepOpen = new Set([activeSubsetField, ...activeFilters.keys()]);
    if (activeStainKind === "metadata") keepOpen.add(activeStainField);
    categoryNodes().forEach((node) => {
      const field = fieldFromCategory(node);
      node.dataset.flybaseField = field;
      if (keepOpen.has(field)) ensureExpanded(node);
      else if (!advancedOpen) ensureCollapsed(node);
    });
  }

  function sync() {
    pending = false;
    setupDocument();
    requestSchema();
    ensureToolbar();
    prepareNativeCategories();
    renderToolbar();
    if (activeStainKind === "metadata") applyDefaultColor();
    clickDefaultLayout();
    applyGraphMode();
  }

  function scheduleSync() {
    if (pending) return;
    pending = true;
    window.setTimeout(sync, 120);
  }

  setupDocument();
  requestSchema();
  scheduleSync();
  const observer = new MutationObserver(scheduleSync);
  observer.observe(document.documentElement, { childList: true, subtree: true });
})();
