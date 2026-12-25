const forumCourse = document.getElementById("forum-course");
if (forumCourse) {
  forumCourse.querySelector("button").hidden = true;
  forumCourse.elements.course.addEventListener("change", () => forumCourse.requestSubmit());
}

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

const materialUpload = document.querySelector("#material-upload");
if (materialUpload) {
  const materialType = materialUpload.elements.document_type;
  const file = materialUpload.elements.file;
  function showMaterialOptions() {
    const slides = materialType.value === "pptx";
    const accept = slides ? ".ppt,.pptx" : ".pdf,application/pdf";
    if (file.accept !== accept) {
      file.value = "";
      file.accept = accept;
    }
    for (const section of materialUpload.querySelectorAll("[data-material]")) {
      const kind = section.dataset.material;
      section.hidden = kind === "pdf" ? slides : kind !== materialType.value;
      if ("disabled" in section) section.disabled = section.hidden;
    }
    materialUpload.elements.title.disabled = slides;
  }
  materialType.addEventListener("change", () => {
    materialUpload.elements.title.value = materialType.selectedOptions[0].textContent.trim();
    showMaterialOptions();
  });
  showMaterialOptions();
  window.addEventListener("pageshow", showMaterialOptions);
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
  if (!link.hash && link.pathname === window.location.pathname) {
    link.setAttribute("aria-current", "page");
  }
}
