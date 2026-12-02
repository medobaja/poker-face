// Poker Face in the browser. Plain script, no build step: every piece of text goes in through textContent.
"use strict";

const $ = (sel) => document.querySelector(sel);

async function api(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) throw new Error(`${path}: ${response.status}`);
  return response.json();
}

async function boot() {
  const list = $("#scenarios");
  for (const s of await api("/scenarios")) {
    const item = document.createElement("li");
    item.textContent = `${s.title}: ${s.character.name}, ${s.character.role}`;
    list.append(item);
  }
}

boot().catch((err) => { $("#alert").textContent = `Could not load the game: ${err.message}`; });
