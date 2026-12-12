document.querySelector("#handout-form")?.addEventListener("submit", (event) => {
  const button = event.currentTarget.querySelector("button");
  button.disabled = true;
  button.textContent = event.currentTarget.dataset.queued === "true"
    ? "Uploading handout..."
    : "Generating... Keep this page open";
});

for (const button of document.querySelectorAll(".alert-dismissible .btn-close")) {
  button.addEventListener("click", () => button.closest(".alert").remove());
}

for (const link of document.querySelectorAll("nav a")) {
  if (link.pathname === window.location.pathname) {
    link.setAttribute("aria-current", "page");
  }
}
