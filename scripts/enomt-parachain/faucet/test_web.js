// Offline checks for the static receipt and its copy actions. No browser or HTTP server required.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const html = fs.readFileSync(path.join(__dirname, "index.html"), "utf8");
const script = fs.readFileSync(path.join(__dirname, "app.js"), "utf8");
const address = "5" + "A".repeat(47);
const config = { genesis: "0x" + "12".repeat(32), sender: "5" + "B".repeat(47) };
const receipt = {
  status: "submitted", hash: "0x" + "34".repeat(32), accountKey: "0x" + "56".repeat(80),
};

async function page(reply = receipt, status = 202) {
  const element = (dataset) => ({
    dataset, addEventListener(name, fn) { this[name] = fn; },
    focus() { this.focused = true; },
  });
  const fields = {};
  for (const match of html.matchAll(/\bid="([^"]+)"/g)) fields[match[1]] = element();
  fields.receipt.hidden = true;
  const copies = {};
  for (const [, copy] of html.matchAll(/data-copy="(\w+)"/g)) copies[copy] = element({ copy });
  const guides = Array.from(html.matchAll(/data-guide="(\w+)"/g),
    ([, guide]) => element({ guide }));
  const button = { disabled: true };
  const form = Object.assign(element(), { querySelector: () => button, hidden: false });
  const sent = [];
  const clipboard = {};
  const sandbox = {
    document: {
      getElementById: id => fields[id],
      querySelector: selector => selector === "form" && form,
      querySelectorAll: selector => selector === "[data-guide]" ? guides : Object.values(copies),
      createRange: () => ({ selectNodeContents: source => { clipboard.selected = source; } }),
    },
    navigator: { clipboard: { writeText: async text => { clipboard.text = text; } } },
    window: { getSelection: () => ({ removeAllRanges() {}, addRange() {} }) },
    fetch: async (url, options) => {
      if (url === "/config") return { ok: true, json: async () => config };
      assert.equal(url, "/claim");
      sent.push(JSON.parse(options.body));
      return { status, ok: status < 300, json: async () => reply };
    },
    setTimeout() {}, clearTimeout() {},
  };
  vm.runInNewContext(script, sandbox);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(button.disabled, false);
  async function submit(value) {
    fields.address.value = value;
    await form.submit({ preventDefault() {} });
  }
  return { fields, copies, guides, button, form, sent, clipboard, sandbox, submit };
}

test("receipt uses the submitted address and leaves network pins to the verifier", async () => {
  const ui = await page();
  await ui.submit(address);
  assert.deepEqual(ui.sent, [{ address }]);
  assert.equal(ui.fields.recipient.textContent, address);
  assert.equal(ui.fields.hash.textContent, receipt.hash);
  assert.equal(ui.fields.key.textContent, receipt.accountKey);
  assert.equal(ui.fields.receipt.hidden, false);
  assert.equal(ui.fields["receipt-title"].focused, true);
  assert.equal(ui.form.hidden, true);
  await ui.submit(address);
  assert.equal(ui.sent.length, 1);
  for (const key of ["recipient", "hash", "verify"]) {
    await ui.copies[key].click();
    assert.equal(ui.clipboard.text, ui.fields[key].textContent);
  }
  const command = ui.clipboard.text;
  assert.match(command, /^python3 -B scripts\/enomt-parachain\/verify-public\.py /);
  assert.ok(command.includes("--account '" + address + "'"));
  for (const name of ["RPC", "PARA_ID", "GENESIS_HASH", "CODE_HASH", "ANCHOR", "MIN_HEIGHT"]) {
    assert.ok(command.includes('"${' + name + ':?}"'));
  }
  assert.ok(!command.includes(config.genesis));
  assert.ok(!command.includes(receipt.hash));
});

test("guide links use the SDK fork and clipboard failures select text", async () => {
  const ui = await page();
  const prefix = "https://github.com/PolkadotDom/polkadot-sdk/blob/enomt-integration/" +
    "scripts/enomt-parachain/";
  const guides = ["faucet/README.md#try-a-transfer", "PUBLIC-LAUNCH.md#how-to-verify-the-demo"];
  for (const suffix of guides) {
    assert.ok(ui.guides.some(link => link.href === prefix + suffix));
  }
  await ui.submit(address);
  delete ui.sandbox.navigator.clipboard;
  await ui.copies.verify.click();
  assert.equal(ui.clipboard.selected, ui.fields.verify);
});

test("an invalid address cannot become a shell argument or trigger a claim", async () => {
  const ui = await page();
  const invalid = address.slice(0, 47) + "'";
  await ui.submit(invalid);
  assert.deepEqual(ui.sent, []);
  assert.throws(() => ui.sandbox.verificationCommand(invalid), /Invalid address/);
});

test("rejection and ambiguous success never show a receipt", async () => {
  for (const ui of [await page({ error: "Limited" }, 429), await page({})]) {
    await ui.submit(address);
    assert.equal(ui.fields.receipt.hidden, true);
    assert.equal(ui.form.hidden, false);
    assert.equal(ui.button.disabled, false);
    assert.ok(ui.fields.status.textContent.length > 0);
  }
});
