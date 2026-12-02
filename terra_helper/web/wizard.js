"use strict";

const heading = document.querySelector("#heading");
const description = document.querySelector("#description");
const wizard = document.querySelector("#wizard");
const steps = [...document.querySelectorAll("#steps li")];
let current = "";
let submitting = false;
let downloadUrl;

function add(tag, text, parent = wizard) {
  const element = document.createElement(tag);
  if (text) element.textContent = text;
  parent.append(element);
  return element;
}

function button(label, action, parent = wizard, secondary = false) {
  const element = add("button", label, parent);
  element.type = action ? "button" : "submit";
  if (secondary) element.className = "secondary";
  if (action) element.addEventListener("click", action);
  return element;
}

function addHelp(text) {
  const help = add("span");
  help.className = "field-help";
  const trigger = button("i", () => {
    help.classList.add("is-open");
    help.classList.remove("is-dismissed");
  }, help);
  trigger.setAttribute("aria-label", "About these TLS options");
  trigger.setAttribute("aria-describedby", "field-help-text");
  const tooltip = add("span", text, help);
  tooltip.id = "field-help-text";
  tooltip.setAttribute("role", "tooltip");
  help.addEventListener("pointerenter", () => help.classList.remove("is-dismissed"));
  help.addEventListener("focusin", () => help.classList.remove("is-dismissed"));
  help.addEventListener("focusout", () => help.classList.remove("is-open"));
  wizard.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      help.classList.remove("is-open");
      help.classList.add("is-dismissed");
    }
  }, {signal: helpEvents.signal});
}

let helpEvents = new AbortController();

async function submit(payload) {
  if (submitting) return;
  submitting = true;
  try {
    const response = await fetch("submit", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload),
    });
    if (!response.ok) throw new Error("Submission rejected");
    wizard.querySelector("[data-secret]")?.remove();
    await refresh();
  } catch {
    description.textContent = "The response could not be submitted. Try again.";
  } finally {
    submitting = false;
  }
}

function render(state) {
  const {kind, label, options, id} = state;
  if (downloadUrl) {
    URL.revokeObjectURL(downloadUrl);
    downloadUrl = undefined;
  }
  wizard.replaceChildren();
  helpEvents.abort();
  helpEvents = new AbortController();
  wizard.className = "";
  wizard.onsubmit = event => event.preventDefault();
  description.textContent = "";
  const step = kind === "start" ? 0 : kind === "result" ? 2 : 1;
  steps.forEach((element, i) => {
    if (i === step) element.setAttribute("aria-current", "step");
    else element.removeAttribute("aria-current");
  });

  const answer = value => submit({id, value});
  heading.textContent = label || "Discovering inventory";
  let focusTarget = heading;

  if (kind === "start") {
    heading.textContent = "Choose your platform";
    description.textContent = "Select the environment Terraform will connect to.";
    wizard.className = "platforms";
    options.forEach(platform => button(platform, () => answer(platform)));
  } else if (kind === "busy") {
    description.textContent = "Waiting for the provider. This can take a moment.";
  } else if (kind === "error" || kind === "result") {
    heading.textContent = kind === "error" ? "Discovery stopped" : "Review your configuration";
    description.textContent = kind === "error" ? label : "Download the file into a Terraform project directory.";
    if (kind === "result") {
      const preview = add("pre");
      preview.tabIndex = 0;
      preview.setAttribute("aria-label", "Generated Terraform configuration");
      add("code", state.configuration, preview);
    }
    const actions = add("div");
    actions.className = "actions";
    if (kind === "result") {
      const link = add("a", "Download main.tf", actions);
      downloadUrl = URL.createObjectURL(new Blob([state.configuration], {type: "text/plain;charset=utf-8"}));
      link.href = downloadUrl;
      link.download = "main.tf";
      link.className = "download";
    }
    button("Start over", () => submit({action: "reset"}), actions, kind === "result");
  } else if (kind === "confirm") {
    const actions = add("div");
    actions.className = "actions";
    button("No", () => answer(false), actions);
    button("Yes", () => answer(true), actions, true);
  } else if (kind === "inventory") {
    description.textContent = "Choose one storage location, one network bridge, and one template for this VM.";
    const inventory = add("div");
    inventory.className = "inventory";
    const fields = options.map((group, index) => {
      const field = add("div", "", inventory);
      const title = add("label", group.label, field);
      const select = add("select", "", field);
      select.id = `inventory-${index}`;
      title.htmlFor = select.id;
      select.required = true;
      select.size = Math.min(5, Math.max(2, group.options.length));
      group.options.forEach((option, index) => {
        add("option", option, select).value = index;
      });
      select.selectedIndex = -1;
      return select;
    });
    const actions = add("div");
    actions.className = "actions";
    button("Generate Terraform", null, actions);
    wizard.onsubmit = event => {
      event.preventDefault();
      if (fields.every(field => field.selectedIndex >= 0)) {
        answer(fields.map(field => field.selectedIndex));
      }
    };
    focusTarget = fields[0];
  } else {
    let field;
    if (state.help_text) addHelp(state.help_text);
    if (kind === "choice") {
      field = add("select");
      options.forEach((option, index) => {
        add("option", option, field).value = index;
      });
    } else {
      field = add("input");
      field.type = kind === "secret" ? "password" : "text";
      if (kind === "secret" || kind === "visible_secret") field.dataset.secret = "";
      field.autocomplete = "off";
      field.spellcheck = false;
      field.required = kind !== "optional";
    }
    field.setAttribute("aria-labelledby", "heading");
    const actions = add("div");
    actions.className = "actions";
    button("Continue", null, actions);
    wizard.onsubmit = event => {
      event.preventDefault();
      if (kind === "choice" || kind === "optional" || field.value.trim()) {
        answer(kind === "choice" ? Number(field.value) : field.value);
      } else {
        description.textContent = "Enter a value to continue.";
      }
    };
    focusTarget = field;
  }
  if (id) button("Start over", () => submit({id, action: "cancel"}), wizard.querySelector(".actions"), true);
  focusTarget.focus();
}

async function refresh() {
  const response = await fetch("state");
  if (!response.ok) throw new Error("Session unavailable");
  const state = await response.json();
  const key = JSON.stringify(state);
  if (key !== current) {
    current = key;
    render(state);
  }
}

async function poll() {
  try {
    if (!submitting) await refresh();
  } catch {
    description.textContent = "The local Terra Helper service is unavailable. Restart it from your terminal.";
  }
  window.setTimeout(poll, 900);
}

poll();
