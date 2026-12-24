const settings = document.getElementById("quiz-settings");
if (settings) {
  const {course, scope, lecture_start: first, lecture_end: last, source} = settings.elements;
  const status = document.getElementById("availability");
  const check = settings.querySelector('[value="check"]');
  let pending;

  function showLectures() {
    first.disabled = first.parentElement.hidden = scope.value === "course";
    last.disabled = last.parentElement.hidden = scope.value !== "range";
    first.required = !first.disabled;
    last.required = !last.disabled;
    first.labels[0].textContent = scope.value === "single" ? "Lecture" : "First lecture";
    for (const option of last.options) {
      option.disabled = option.value !== "" && Number(option.value) < Number(first.value);
    }
    if (last.selectedOptions[0]?.disabled) last.value = "";
  }

  async function updateCount() {
    pending?.abort();
    showLectures();
    if (!first.checkValidity() || !last.checkValidity()) {
      status.textContent = "Choose your lectures to see availability.";
      return;
    }
    const params = new URLSearchParams();
    for (const field of [course, scope, first, last, source]) {
      if (!field.disabled) params.set(field.name, field.value);
    }
    pending = new AbortController();
    status.textContent = "Checking availability…";
    try {
      const response = await fetch(settings.dataset.availability + "?" + params, {signal: pending.signal});
      if (!response.ok) throw new Error();
      const {available} = await response.json();
      status.textContent = `${available} approved question${available === 1 ? "" : "s"} available`;
      check.hidden = true;
    } catch (error) {
      if (error.name === "AbortError") return;
      status.textContent = "Use Check availability to refresh the count.";
      check.hidden = false;
    }
  }

  check.hidden = true;
  course.addEventListener("change", () => {
    window.location.assign("?course=" + encodeURIComponent(course.value));
  });
  for (const field of [scope, first, last, source]) {
    field.addEventListener("change", updateCount);
  }
  showLectures();
  window.addEventListener("pageshow", event => {
    if (event.persisted || settings.querySelector(".errorlist")) updateCount();
  });
}
