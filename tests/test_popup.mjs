import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import test from "node:test";

const code = fs.readFileSync(new URL("../extension/popup.js", import.meta.url), "utf8");
function popup(response) {
  const elements = new Map();
  const querySelector = id => {
    if (!elements.has(id)) elements.set(id, {});
    return elements.get(id);
  };
  const stored = {bridgeToken: "fixture", bridgeHealth: {authenticated: true, port: 8767}};
  const chrome = {storage: {local: {
    get: async (_, callback) => { callback?.(stored); return stored; },
    set: async patch => Object.assign(stored, patch)
  }, onChanged: {addListener() {}}}};
  vm.runInNewContext(code, {document: {querySelector}, chrome, fetch: async () => response});
  return {get: querySelector, stored};
}
test("expire displays the bridge rejection", async () => {
  const ui = popup({ok:false, status:401, json:async () => ({ok:false, reason:"AUTH_REJECTED"})});
  await ui.get("#expirePending").onclick();
  assert.equal(ui.get("#status").textContent, "Expire failed: AUTH_REJECTED");
});
test("a missing count cannot become a zero-count receipt", async () => {
  const ui = popup({ok:true, status:200, json:async () => ({ok:true})});
  await ui.get("#expirePending").onclick();
  assert.match(ui.get("#status").textContent, /Missing count/);
});
test("zero returned by the authenticated bridge remains valid", async () => {
  const ui = popup({ok:true, status:200, json:async () => ({ok:true, expired:0})});
  await ui.get("#expirePending").onclick();
  assert.equal(ui.get("#status").textContent, "Expired pending events: 0");
});
