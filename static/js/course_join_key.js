const keyInput = document.querySelector("#key-form input[name=join_key]");
const toggleKey = document.getElementById("toggle-key");
const generateKey = document.getElementById("generate-key");
const copyKey = document.getElementById("copy-key");
const feedback = document.getElementById("key-feedback");

function showKey(visible) {
  keyInput.type = visible ? "text" : "password";
  toggleKey.textContent = visible ? "Hide" : "Show";
}

toggleKey.hidden = false;
toggleKey.addEventListener("click", () => showKey(keyInput.type === "password"));
generateKey.hidden = !window.crypto?.getRandomValues;
generateKey.addEventListener("click", () => {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  keyInput.value = Array.from(bytes, byte => alphabet[byte & 63]).join("");
  showKey(true);
  feedback.textContent = "Copy the new key, then save it to activate it.";
});
keyInput.addEventListener("input", () => { feedback.textContent = ""; });
copyKey.hidden = !navigator.clipboard?.writeText;
copyKey.addEventListener("click", async () => {
  if (!keyInput.value.trim() || !keyInput.reportValidity()) return;
  try {
    await navigator.clipboard.writeText(keyInput.value.trim());
    feedback.textContent = "Key copied. Save it to activate it.";
  } catch {
    showKey(true);
    keyInput.select();
    feedback.textContent = "Copy the selected key manually.";
  }
});
