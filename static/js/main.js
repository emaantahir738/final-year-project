for (const button of document.querySelectorAll("button[data-confirm]")) {
  button.addEventListener("click", (event) => {
    if (!window.confirm(button.dataset.confirm)) event.preventDefault();
  });
}

for (const form of document.querySelectorAll("[data-generate-outline]")) {
  form.addEventListener("submit", () => {
    const button = form.querySelector("button");
    button.disabled = true;
    button.textContent = "Creating content...";
  });
}

const materialType = document.querySelector("#id_document_type");
const documentTitle = materialType?.form?.querySelector("#id_title");
if (documentTitle) {
  materialType.addEventListener("change", () => {
    documentTitle.value = materialType.selectedOptions[0].textContent.trim();
  });
}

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
