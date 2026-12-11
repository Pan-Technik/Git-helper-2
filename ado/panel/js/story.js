"use strict";

// Panel boczny: nowa story, edycja story i klonowanie do następnego sprintu.

function openDrawer(content) {
  app.lastFocus = document.activeElement;

  const drawer = $("drawer");
  drawer.textContent = "";
  drawer.append(content);
  drawer.classList.add("open");
  drawer.setAttribute("aria-hidden", "false");

  const first = drawer.querySelector("input, textarea, select");
  if (first) {
    first.focus();
  }
}

function closeDrawer() {
  const drawer = $("drawer");
  drawer.classList.remove("open");
  drawer.setAttribute("aria-hidden", "true");

  if (app.lastFocus) {
    app.lastFocus.focus();
  }
}

function field(label, control, hint) {
  control.id = "f" + Math.random().toString(36).slice(2, 8);
  return [
    el("label", {for: control.id}, label),
    control,
    hint ? el("p", {class: "hint"}, hint) : null,
  ];
}

function storyInputs(story) {
  const inputs = {
    title: el("input", {type: "text", value: story.title, required: true}),
    sp: el("input", {type: "text", inputmode: "decimal", value: spText(story)}),
    tags: el("input", {type: "text", value: story.tags || ""}),
    desc: el("textarea"),
    ac: el("textarea"),
    parent: el("input", {type: "text", inputmode: "numeric"}),
    tasks: el("textarea", {placeholder: "Jeden task w linii"}),
    error: el("p", {class: "fielderr", role: "alert"}),
  };
  inputs.desc.value = htmlToText(story.description);
  inputs.ac.value = htmlToText(story.ac);
  return inputs;
}

function openStory(story, startClone) {
  const isNew = !story;
  if (isNew) {
    story = {title: "", sp: null, tags: "", description: "", ac: "", state: "New", tasks: []};
  }
  const inputs = storyInputs(story);

  const onSubmit = (e) => {
    e.preventDefault();
    saveStory(story, inputs, isNew);
  };

  const form = el("form", {onsubmit: onSubmit},
    el("button", {type: "button", class: "close", "aria-label": "Zamknij", onclick: closeDrawer}, "×"),
    el("h2", {id: "drawerTitle"}, isNew ? "Nowa story" : "Story #" + story.id),
    field("Tytuł", inputs.title),
    inputs.error,
    el("div", {class: "row2"},
      el("div", {}, field("Story Points", inputs.sp)),
      el("div", {}, field("Tagi", inputs.tags, "Rozdziel średnikiem"))),
    field("Opis", inputs.desc),
    field("Acceptance Criteria", inputs.ac, "Każde kryterium w osobnej linii"),
    isNew ? field("Rodzic (ID Feature'a)", inputs.parent, "Opcjonalnie") : null,
    isNew ? field("Taski", inputs.tasks, "Powstaną pod story, w tym sprincie, przypisane do ciebie") : null,
    el("div", {class: "actions"},
      el("button", {type: "submit", class: "btn primary"}, isNew ? "Dodaj story" : "Zapisz zmiany"),
      el("button", {type: "button", class: "btn", onclick: closeDrawer}, "Anuluj")),
    !isNew && typeof story.id === "number" ? cloneBox(story, startClone) : null);

  openDrawer(form);
}

async function saveStory(story, inputs, isNew) {
  const values = readStoryForm(inputs, isNew);
  if (!values) {
    return;
  }

  try {
    if (isNew) {
      await createStory(values);
    } else {
      await updateStory(story, values);
    }
    closeDrawer();
    await loadState();
    poll();
  } catch (e) {
    inputs.error.textContent = e.message;
  }
}

function readStoryForm(inputs, isNew) {
  const title = inputs.title.value.trim();
  if (!title) {
    return formError(inputs, inputs.title, "Wpisz tytuł story.");
  }

  const spRaw = inputs.sp.value.trim();
  const sp = spRaw === "" ? null : parseHours(spRaw);
  if (spRaw !== "" && sp === null) {
    return formError(inputs, inputs.sp, "Story Points muszą być liczbą.");
  }

  const parent = inputs.parent.value.trim();
  if (isNew && parent && !/^\d+$/.test(parent)) {
    return formError(inputs, inputs.parent, "Rodzic to numer ID, np. 123456.");
  }

  inputs.error.textContent = "";
  return {
    title,
    sp,
    tags: inputs.tags.value.trim(),
    description: inputs.desc.value,
    ac: inputs.ac.value,
    parent: parent ? Number(parent) : null,
    tasks: inputs.tasks.value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean),
  };
}

function formError(inputs, input, message) {
  inputs.error.textContent = message;
  input.setAttribute("aria-invalid", "true");
  input.focus();
  return null;
}

async function createStory(values) {
  const {tasks, ...story} = values;
  const created = await api("POST", "/api/stories", story);

  for (const title of tasks) {
    await api("POST", `/api/stories/${created.tmp_id}/tasks`, {title});
  }
  notice("Dodano story " + values.title + ".");
}

// wysyłamy tylko pola, które się zmieniły
async function updateStory(story, values) {
  const fields = {};

  if (values.title !== story.title) {
    fields[FIELD.title] = values.title;
  }
  if (values.sp !== (story.sp ?? null)) {
    fields[FIELD.sp] = values.sp === null ? "" : values.sp;
  }
  if (values.tags !== (story.tags || "")) {
    fields[FIELD.tags] = values.tags;
  }
  if (values.description.trim() !== htmlToText(story.description)) {
    fields[FIELD.desc] = textToHtml(values.description);
  }
  if (values.ac.trim() !== htmlToText(story.ac)) {
    fields[FIELD.ac] = textToHtml(values.ac);
  }

  if (Object.keys(fields).length) {
    await api("POST", "/api/items/" + story.id, {fields});
  }
}

// ---- klonowanie

function cloneBox(story, startClone) {
  const box = el("div", {class: "clonebox"},
    el("h3", {}, "Następny sprint"),
    el("p", {class: "hint"}, "Tworzy kopię tej story z niezamkniętymi taskami w następnym sprincie. Ta story zostaje bez zmian."));

  const button = el("button", {type: "button", class: "btn"}, "Sklonuj do następnego sprintu");
  button.addEventListener("click", () => showClonePreview(story, box, button));
  box.append(button);

  if (startClone) {
    setTimeout(() => {
      box.scrollIntoView({block: "start"});
      showClonePreview(story, box, button);
    }, 0);
  }
  return box;
}

async function showClonePreview(story, box, button) {
  button.disabled = true;
  button.textContent = "Sprawdzam następny sprint…";

  let preview;
  try {
    preview = await api("GET", `/api/stories/${story.id}/clone-preview`);
  } catch (e) {
    button.disabled = false;
    button.textContent = "Sklonuj do następnego sprintu";
    box.append(el("p", {class: "fielderr"}, e.message));
    return;
  }

  button.remove();
  if (!preview.target) {
    box.append(el("p", {class: "fielderr"}, "Zespół nie ma ustawionego następnego sprintu."));
    return;
  }

  const tasks = preview.tasks;
  const summary = tasks.length
    ? `Powstanie story w ${preview.target.name} z taskami:`
    : `Powstanie story w ${preview.target.name} bez tasków (wszystkie są zamknięte).`;

  box.append(
    el("p", {}, summary),
    tasks.length ? el("ul", {}, tasks.map((task) => el("li", {}, task.title))) : null,
    el("div", {class: "actions"},
      el("button", {type: "button", class: "btn primary", onclick: () => cloneStory(story, box)}, "Sklonuj"),
      el("button", {type: "button", class: "btn", onclick: closeDrawer}, "Anuluj")));
}

async function cloneStory(story, box) {
  try {
    await api("POST", `/api/stories/${story.id}/clone`);
    closeDrawer();
    notice("Klonuję story do następnego sprintu - postęp na górze strony.");
    poll();
  } catch (e) {
    box.append(el("p", {class: "fielderr"}, e.message));
  }
}
