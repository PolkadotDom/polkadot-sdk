"use strict";
const form = document.querySelector("form");
const button = form.querySelector("button");
const byId = (id) => document.getElementById(id);
const statusText = byId("status");
const account = /^5[1-9A-HJ-NP-Za-km-z]{47}$/;
const hash = /^0x[0-9a-f]{64}$/;
const docs = "https://github.com/PolkadotDom/polkadot-sdk/blob/enomt-integration/" +
  "scripts/enomt-parachain/";

for (const link of document.querySelectorAll("[data-guide]")) {
  link.href = docs + (link.dataset.guide === "trial"
    ? "faucet/README.md#try-a-transfer"
    : "PUBLIC-LAUNCH.md#how-to-verify-the-demo");
}

function verificationCommand(address) {
  // The only dynamic shell argument must be a single base58 account.
  if (!account.test(address)) throw new Error("Invalid address");
  return [
    "python3 -B scripts/enomt-parachain/verify-public.py",
    '  --bin-dir "${BIN:?}" --rpc "${RPC:?}"',
    "  --account '" + address + "'",
    '  --para-id "${PARA_ID:?}" --genesis "${GENESIS_HASH:?}"',
    '  --code-hash "${CODE_HASH:?}" --anchor "${ANCHOR:?}"',
    '  --min-height "${MIN_HEIGHT:?}" --out "${NEW_EVIDENCE_DIRECTORY:?}"',
  ].join(" \\\n");
}

for (const control of document.querySelectorAll("[data-copy]")) {
  const label = control.textContent;
  let timer;
  control.addEventListener("click", async () => {
    const source = byId(control.dataset.copy);
    clearTimeout(timer);
    try {
      await navigator.clipboard.writeText(source.textContent);
      control.textContent = "Copied";
      byId("copy-status").textContent = "Copied to clipboard.";
    } catch {
      const range = document.createRange();
      range.selectNodeContents(source);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      control.textContent = "Selected";
      byId("copy-status").textContent = "Use your device’s Copy action on the selected text.";
    }
    timer = setTimeout(() => { control.textContent = label; }, 2500);
  });
}

async function configure() {
  try {
    const response = await fetch("/config");
    if (!response.ok) throw new Error();
    const config = await response.json();
    if (!hash.test(config.genesis) || !account.test(config.sender)) throw new Error();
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
  const address = byId("address").value;
  if (!account.test(address)) {
    statusText.textContent = "Check the 48-character SS58 address with prefix 42.";
    return;
  }
  button.disabled = true;
  byId("address").readOnly = true;
  statusText.textContent = "Submitting transfer…";
  try {
    const response = await fetch("/claim", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ address }),
    });
    const result = await response.json();
    if (!response.ok) {
      statusText.textContent = result.error || "Claim unsuccessful. Please try later.";
      return;
    }
    if (response.status !== 202 || result.status !== "submitted" || !hash.test(result.hash)
        || !/^0x[0-9a-f]{160}$/.test(result.accountKey)) throw new Error();
    byId("recipient").textContent = address;
    byId("hash").textContent = result.hash;
    byId("key").textContent = result.accountKey;
    byId("verify").textContent = verificationCommand(address);
    byId("intro").hidden = true;
    form.hidden = true;
    byId("receipt").hidden = false;
    statusText.textContent = "";
    byId("receipt-title").focus();
  } catch {
    statusText.textContent = "Submission uncertain. Check your balance before trying again.";
  } finally {
    button.disabled = form.hidden;
    byId("address").readOnly = false;
  }
});

configure();
