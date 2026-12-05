const expected=document.querySelector("#expected"),token=document.querySelector("#token"),status=document.querySelector("#status"),health=document.querySelector("#health");
chrome.storage.local.get({expected:"GPT-5.6 Sol",bridgeToken:"",bridgeHealth:null},v=>{expected.value=v.expected;token.value=v.bridgeToken||"";renderHealth(v.bridgeHealth)});
function renderHealth(h){if(!h){health.textContent="Bridge: unverified";return}health.textContent=h.ok===false?"Bridge: DEGRADED "+(h.degraded||""):"Bridge: "+(h.notification||"connected")+" / "+(h.security_posture||"security unverified");health.className=h.ok===false?"bad":"ok"}
document.querySelector("#saveExpected").onclick=()=>chrome.storage.local.set({expected:expected.value},()=>status.textContent="Expected model explicitly set: "+expected.value);
document.querySelector("#saveToken").onclick=()=>{const v=token.value.trim();if(!v){status.textContent="Token required";return}chrome.storage.local.set({bridgeToken:v},()=>status.textContent="Bridge token provisioned")};
document.querySelector("#clearToken").onclick=()=>chrome.storage.local.set({bridgeToken:"",bridgeHealth:{ok:false,degraded:"TOKEN_CLEARED"}},()=>{token.value="";status.textContent="Local extension token cleared. Bridge token was NOT rotated."});
chrome.storage.onChanged.addListener((c,a)=>{if(a==="local"&&c.bridgeHealth)renderHealth(c.bridgeHealth.newValue)});

async function admin(path, body = {}) {
  const {bridgeToken, bridgeHealth} = await chrome.storage.local.get({bridgeToken: "", bridgeHealth: null});
  const port = bridgeHealth?.port;
  if (bridgeHealth?.authenticated !== true || !Number.isInteger(port) ||
      port < 8765 || port > 8864 || !bridgeToken) throw new Error("Bridge not authenticated");
  const response = await fetch("http://127.0.0.1:" + port + path, {
    method: "POST", redirect: "error", cache: "no-store",
    headers: {"content-type": "application/json", "X-SwitchSnitch-Token": bridgeToken, "X-SwitchSnitch-Surface": "POPUP"},
    body: JSON.stringify(body)
  });
  const data = await response.json();
  if (!response.ok || data?.ok !== true) throw new Error(data?.reason || "HTTP " + response.status);
  return data;
}
document.querySelector("#rotateToken").onclick = async () => {
  try {
    const data = await admin("/rotate-token");
    if (typeof data.token !== "string" || !data.token) throw new Error("Missing token in bridge receipt");
    await chrome.storage.local.set({bridgeToken: data.token});
    token.value = data.token;
    status.textContent = "Token rotated and extension updated";
  } catch (error) { status.textContent = "Rotation failed: " + error.message; }
};
document.querySelector("#expirePending").onclick = async () => {
  try {
    const data = await admin("/expire-pending");
    if (!Number.isInteger(data.expired) || data.expired < 0) throw new Error("Missing count in bridge receipt");
    status.textContent = "Expired pending events: " + data.expired;
  } catch (error) { status.textContent = "Expire failed: " + error.message; }
};
