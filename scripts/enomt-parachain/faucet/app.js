"use strict";
const form = document.querySelector("form");
const button = form.querySelector("button");
const byId = (id) => document.getElementById(id);
const statusText = byId("status");

async function configure() {
  try {
    const response = await fetch("/config");
    if (!response.ok) throw new Error();
    const config = await response.json();
    byId("genesis").textContent = config.genesis;
    byId("sender").textContent = config.sender;
    statusText.textContent = "";
    button.disabled = false;
  } catch {
    statusText.textContent = "Could not load the faucet. Please reload the page.";
  }
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (button.disabled) return;
  button.disabled = true;
  byId("receipt").hidden = true;
  statusText.textContent = "Submitting transfer…";
  try {
    const response = await fetch("/claim", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ address: byId("address").value }),
    });
    const result = await response.json();
    if (!response.ok) {
      statusText.textContent = result.error;
      return;
    }
    byId("hash").textContent = result.hash;
    byId("key").textContent = result.accountKey;
    byId("receipt").hidden = false;
    statusText.textContent = "Transfer submitted. Save your transaction hash below.";
  } catch {
    statusText.textContent = "Connection lost. Check your balance before trying again.";
  } finally {
    button.disabled = false;
  }
});

configure();
