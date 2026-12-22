const lectureControls = document.getElementById("lecture-controls");
if (lectureControls) {
  const lectures = Array.from(document.querySelectorAll("details.lecture-card"));
  const expand = lectureControls.querySelector("[data-expand]");
  const collapse = lectureControls.querySelector("[data-collapse]");

  function updateControls() {
    expand.disabled = lectures.every(lecture => lecture.open);
    collapse.disabled = lectures.every(lecture => !lecture.open);
  }

  function revealLecture(hash) {
    const target = document.getElementById(hash.slice(1));
    if (!target?.closest(".lecture-card")) return;
    for (let node = target; node; node = node.parentElement) {
      if (node.tagName === "DETAILS") node.open = true;
    }
    target.scrollIntoView();
  }

  expand.addEventListener("click", () => lectures.forEach(lecture => lecture.open = true));
  collapse.addEventListener("click", () => lectures.forEach(lecture => lecture.open = false));
  lectures.forEach(lecture => lecture.addEventListener("toggle", updateControls));
  window.addEventListener("hashchange", () => revealLecture(location.hash));
  // Clicking the current fragment again does not trigger hashchange.
  document.addEventListener("click", event => {
    const link = event.target.closest("a[href]");
    if (link && link.href === location.href) revealLecture(link.hash);
  });
  lectureControls.hidden = false;
  revealLecture(location.hash);
  updateControls();
}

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
