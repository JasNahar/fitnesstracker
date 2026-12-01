/* FitDhaba single-page app: accounts, onboarding, today, meal plans, tracker, AI coach, settings. */
"use strict";

const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
const app = $("#app");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const r0 = (n) => Math.round(Number(n) || 0);
const r1 = (n) => Math.round((Number(n) || 0) * 10) / 10;
const store = {
  get(k) { try { return localStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch { /* private mode */ } },
};

const S = { token: store.get("fd_token"), me: null, draft: null, step: 0, plan: null, handlers: {}, chart: null };

// --- API ---------------------------------------------------------------------------------------
async function api(path, { method = "GET", body } = {}) {
  const res = await fetch("/api" + path, {
    method,
    headers: { "Content-Type": "application/json", ...(S.token ? { Authorization: "Bearer " + S.token } : {}) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let data = null;
  try { data = await res.json(); } catch { /* empty body */ }
  if (res.status === 401 && S.token) { signOut(); throw new Error("Your session ended. Please log in again."); }
  if (!res.ok) {
    const d = data && data.detail;
    const msg = Array.isArray(d) ? d.map((x) => (x.loc ? x.loc.at(-1) + ": " : "") + x.msg).join(", ") : d;
    throw new Error(msg || `Something went wrong (${res.status}).`);
  }
  return data;
}

function toast(msg, ms = 2600) {
  const t = $("#toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { t.hidden = true; }, ms);
}

async function busy(btn, fn) {
  const label = btn ? btn.innerHTML : "";
  if (btn) { btn.disabled = true; btn.innerHTML = `<span class="spinner"></span> ${label}`; }
  try { return await fn(); }
  catch (e) { toast(e.message, 4000); }
  finally { if (btn && btn.isConnected) { btn.disabled = false; btn.innerHTML = label; } }
}

function md(text) {
  // Tiny, safe markdown: escape first, then bold, italics, bullets and paragraphs.
  const lines = esc(text).split("\n");
  let html = "", list = false;
  for (const raw of lines) {
    const line = raw.replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/(^|\s)\*(\S.+?)\*/g, "$1<i>$2</i>");
    const m = line.match(/^\s*(?:[-*•]|\d+\.)\s+(.*)/);
    if (m) { if (!list) { html += "<ul>"; list = true; } html += `<li>${m[1]}</li>`; continue; }
    if (list) { html += "</ul>"; list = false; }
    if (line.trim()) html += `<p>${line}</p>`;
  }
  return html + (list ? "</ul>" : "");
}

// --- Theme and account menu --------------------------------------------------------------------
function applyTheme() {
  const t = store.get("fd_theme") || "system";
  if (t === "system") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.setAttribute("data-theme", t);
}
applyTheme();

function initials(name) {
  return (name || "?").trim().split(/\s+/).slice(0, 2).map((w) => w[0]).join("").toUpperCase();
}

function paintAccount() {
  const u = S.me && S.me.user;
  $("#topbar").hidden = !u;
  if (!u) return;
  for (const el of [$("#avatarBtn"), $("#menuAvatar")]) {
    el.textContent = initials(u.name);
    el.style.background = u.avatar_color || "var(--brand)";
  }
  $("#menuName").textContent = u.name;
  $("#menuEmail").textContent = u.email;
  $("#avatarBtn").title = `${u.name}\n${u.email}`;
}

const menu = $("#accountMenu");
$("#avatarBtn").addEventListener("click", (e) => {
  e.stopPropagation();
  menu.hidden = !menu.hidden;
  $("#avatarBtn").setAttribute("aria-expanded", String(!menu.hidden));
});
document.addEventListener("click", (e) => { if (!menu.hidden && !menu.contains(e.target)) menu.hidden = true; });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") menu.hidden = true; });
menu.addEventListener("click", (e) => { if (e.target.closest("a")) menu.hidden = true; });
$("#signOut").addEventListener("click", () => { menu.hidden = true; signOut(); });

function signOut() {
  S.token = null; S.me = null; S.plan = null;
  store.set("fd_token", null);
  paintAccount();
  location.hash = "#/login";
  route();
}

// --- Event delegation: views register handlers by data-act / data-form ------------------------
app.addEventListener("click", (e) => {
  const el = e.target.closest("[data-act]");
  if (el && app.contains(el) && S.handlers[el.dataset.act]) { e.preventDefault(); S.handlers[el.dataset.act](el, e); }
});
app.addEventListener("submit", (e) => {
  const f = e.target.closest("form[data-form]");
  if (f && S.handlers[f.dataset.form]) { e.preventDefault(); S.handlers[f.dataset.form](f, e); }
});
app.addEventListener("input", (e) => {
  const el = e.target.closest("[data-input]");
  if (el && S.handlers[el.dataset.input]) S.handlers[el.dataset.input](el, e);
});
app.addEventListener("change", (e) => {
  const el = e.target.closest("[data-change]");
  if (el && S.handlers[el.dataset.change]) S.handlers[el.dataset.change](el, e);
});

// --- Router ------------------------------------------------------------------------------------
const VIEWS = { login: viewAuth, welcome: viewWizard, profile: viewWizard, today: viewToday, plans: viewPlans,
  tracker: viewTracker, coach: viewCoach, settings: viewSettings };

async function route() {
  const name = (location.hash.replace(/^#\/?/, "").split("/")[0]) || "today";
  if (S.chart) { S.chart.destroy(); S.chart = null; }
  S.handlers = {};
  if (name !== "welcome" && name !== "profile") S.draft = null;
  if (!S.token) { if (name !== "login") history.replaceState(null, "", "#/login"); return viewAuth(); }
  if (!S.me) {
    try { S.me = await api("/me"); } catch (e) { if (!S.token) return; app.innerHTML = `<div class="error">${esc(e.message)}</div>`; return; }
    paintAccount();
  }
  if (!S.me.onboarded && name !== "welcome" && name !== "settings") { location.hash = "#/welcome"; return; }
  if (name === "login") { location.hash = S.me.onboarded ? "#/today" : "#/welcome"; return; }
  $$("#tabs a").forEach((a) => a.classList.toggle("active", a.dataset.tab === name));
  window.scrollTo(0, 0);
  const view = VIEWS[name] || viewToday;
  app.innerHTML = `<div class="empty"><span class="spinner"></span></div>`;
  try { await view(name); } catch (e) { app.innerHTML = `<div class="card error">${esc(e.message)}</div>`; }
}
window.addEventListener("hashchange", route);

// --- Login / sign up ---------------------------------------------------------------------------
function viewAuth() {
  $("#topbar").hidden = true;
  let mode = "signup";
  const draw = () => {
    app.innerHTML = `
    <section class="auth">
      <div class="auth-hero">
        <span class="badge orange">Indian diet and fitness tracker</span>
        <h1>Eat the food you grew up with, and still hit your goals.</h1>
        <p class="lead">FitDhaba learns how you eat, builds meal plans from 1,800+ Indian dishes and packaged foods,
          and tracks your weight and workouts with an AI coach that knows ICMR guidelines.</p>
        <ul class="auth-points">
          <li><span class="dot">🍛</span><div><b>Meal plans from your history</b><span class="muted">or ask for anything: "South Indian, high protein, no paneer".</span></div></li>
          <li><span class="dot">📈</span><div><b>Weight tracker with milestones</b><span class="muted">25%, 50%, 75% and goal markers, streaks and badges.</span></div></li>
          <li><span class="dot">🤖</span><div><b>Agentic AI coach</b><span class="muted">LangGraph agent with RAG over Indian nutrition research.</span></div></li>
        </ul>
      </div>
      <div class="card auth-card">
        <div class="seg" style="margin-bottom:18px">
          <button data-act="mode" data-mode="signup" class="${mode === "signup" ? "on" : ""}">Create account</button>
          <button data-act="mode" data-mode="login" class="${mode === "login" ? "on" : ""}">Log in</button>
        </div>
        <form data-form="auth" class="stack">
          <h2>${mode === "signup" ? "Create your account" : "Welcome back"}</h2>
          ${mode === "signup" ? `<label class="field"><span>Your name</span><input class="input" name="name" autocomplete="name" required maxlength="120"></label>` : ""}
          <label class="field"><span>Email</span><input class="input" name="email" type="email" autocomplete="email" required></label>
          <label class="field"><span>Password</span><input class="input" name="password" type="password" minlength="${mode === "signup" ? 8 : 1}"
            autocomplete="${mode === "signup" ? "new-password" : "current-password"}" required>
            ${mode === "signup" ? `<small class="muted">At least 8 characters.</small>` : ""}</label>
          <div class="error" id="authErr" hidden></div>
          <button class="btn primary" style="width:100%;justify-content:center">${mode === "signup" ? "Create account" : "Log in"}</button>
        </form>
      </div>
    </section>`;
  };
  S.handlers.mode = (el) => { mode = el.dataset.mode; draw(); };
  S.handlers.auth = async (form) => {
    const body = Object.fromEntries(new FormData(form));
    const err = $("#authErr");
    err.hidden = true;
    await busy($("button.primary", form), async () => {
      try {
        const res = await api(mode === "signup" ? "/auth/signup" : "/auth/login", { method: "POST", body });
        S.token = res.token;
        store.set("fd_token", res.token);
        S.me = await api("/me");
        paintAccount();
        location.hash = S.me.onboarded ? "#/today" : "#/welcome";
        route();
      } catch (e) { err.textContent = e.message; err.hidden = false; }
    });
  };
  draw();
}

// --- Onboarding wizard (also used to edit the profile) -----------------------------------------
const GOALS = [
  ["weight_loss", "Lose weight", "A gentle calorie deficit with high protein"],
  ["muscle_gain", "Build muscle", "A small surplus with 1.6-2 g protein per kg"],
  ["maintain", "Maintain weight", "Eat at maintenance, improve food quality"],
  ["manage_condition", "Manage a health condition", "Diabetes, PCOS, BP, thyroid and more"],
  ["athletic_performance", "Sports performance", "Fuel training and recovery"],
  ["general_health", "Eat healthier", "Balanced Indian meals, less junk"],
];
const ACTIVITY = [
  ["sedentary", "Mostly sitting", "Desk job, little exercise"],
  ["light", "Lightly active", "Walks, exercise 1-3 days a week"],
  ["moderate", "Moderately active", "Exercise 3-5 days a week"],
  ["active", "Very active", "Hard exercise 6-7 days a week"],
  ["athlete", "Athlete", "Training twice a day or a physical job"],
];
const PACE = [["slow", "Steady", "0.25 kg a week"], ["normal", "Recommended", "0.5 kg a week"], ["fast", "Faster", "0.75 kg a week"]];
const DIETS = [
  ["vegetarian", "Vegetarian", "Dairy, no eggs or meat"], ["eggetarian", "Eggetarian", "Vegetarian plus eggs"],
  ["non_vegetarian", "Non-vegetarian", "Chicken, fish, mutton, eggs"], ["vegan", "Vegan", "No dairy, eggs or meat"],
  ["jain", "Jain", "No root vegetables, onion or garlic"],
];
const REGIONS = ["North Indian", "South Indian", "West Indian", "East Indian"];
const CONDITIONS = [
  ["diabetes", "Diabetes"], ["prediabetes", "Prediabetes"], ["pcos", "PCOS / PCOD"], ["thyroid", "Thyroid"],
  ["hypertension", "High BP"], ["high_cholesterol", "High cholesterol"], ["heart_disease", "Heart disease"],
  ["fatty_liver", "Fatty liver"], ["kidney_disease", "Kidney disease"], ["anemia", "Anaemia"],
  ["celiac", "Celiac / gluten-free"], ["ibs", "IBS / acidity"], ["pregnancy", "Pregnant"],
];
const label = (list, key) => (list.find((x) => x[0] === key) || [key, key])[1];

const WIZ = [
  {
    title: "Tell us about you", sub: "We use this to work out your calorie and protein needs (Mifflin-St Jeor).",
    render: (a) => `
      <div class="fields">
        <label class="field" style="grid-column:1/-1"><span>Name</span><input class="input" data-input="set" data-key="name" value="${esc(a.name)}"></label>
        <label class="field"><span>Age</span><input class="input" type="number" min="13" max="100" data-input="set" data-key="age" value="${esc(a.age)}"></label>
        <div class="field"><span style="display:block;font-weight:500;margin-bottom:6px">Sex</span>
          <div class="chips">${[["female", "Female"], ["male", "Male"]].map(([k, l]) => `<button class="chip ${a.gender === k ? "on" : ""}" data-act="pick" data-key="gender" data-val="${k}">${l}</button>`).join("")}</div></div>
        <label class="field"><span>Height (cm)</span><input class="input" type="number" min="120" max="230" data-input="set" data-key="height_cm" value="${esc(a.height_cm)}"></label>
        <label class="field"><span>Weight (kg)</span><input class="input" type="number" step="0.1" min="30" max="250" data-input="set" data-key="weight_kg" value="${esc(a.weight_kg)}"></label>
      </div>`,
    check: (a) => (!a.age || a.age < 13 || a.age > 100) ? "Enter an age between 13 and 100." :
      (!a.height_cm || a.height_cm < 120 || a.height_cm > 230) ? "Enter your height in cm (120-230)." :
      (!a.weight_kg || a.weight_kg < 30 || a.weight_kg > 250) ? "Enter your weight in kg (30-250)." : "",
  },
  {
    title: "What's your main goal?", sub: "You can change this any time from your profile.",
    render: (a) => `
      <div class="choices">${GOALS.map(([k, t, d]) => `<button class="choice ${a.goal === k ? "on" : ""}" data-act="pick" data-key="goal" data-val="${k}"><b>${t}</b><span>${d}</span></button>`).join("")}</div>
      ${["weight_loss", "muscle_gain"].includes(a.goal) ? `
        <div class="fields" style="margin-top:18px">
          <label class="field"><span>Target weight (kg)</span><input class="input" type="number" step="0.1" data-input="set" data-key="target_weight_kg" value="${esc(a.target_weight_kg)}"></label>
        </div>` : ""}
      ${a.goal === "weight_loss" ? `<h3 style="margin-top:18px">How fast?</h3>
        <div class="choices">${PACE.map(([k, t, d]) => `<button class="choice ${a.pace === k ? "on" : ""}" data-act="pick" data-key="pace" data-val="${k}"><b>${t}</b><span>${d}</span></button>`).join("")}</div>` : ""}`,
    check: (a) => !a.goal ? "Pick a goal." :
      (a.goal === "weight_loss" && a.target_weight_kg && Number(a.target_weight_kg) >= Number(a.weight_kg)) ? "For weight loss, the target should be below your current weight." :
      (a.goal === "muscle_gain" && a.target_weight_kg && Number(a.target_weight_kg) <= Number(a.weight_kg)) ? "For muscle gain, the target should be above your current weight." :
      (a.target_weight_kg && (a.target_weight_kg < 30 || a.target_weight_kg > 250)) ? "Enter a target weight between 30 and 250 kg." : "",
  },
  {
    title: "How active are you?", sub: "Your daily activity sets how many calories you burn.",
    render: (a) => `<div class="choices">${ACTIVITY.map(([k, t, d]) => `<button class="choice ${a.activity === k ? "on" : ""}" data-act="pick" data-key="activity" data-val="${k}"><b>${t}</b><span>${d}</span></button>`).join("")}</div>`,
    check: (a) => a.activity ? "" : "Pick your activity level.",
  },
  {
    title: "How do you eat?", sub: "Meal plans and food search follow your diet and the cuisines you like.",
    render: (a) => `
      <div class="choices">${DIETS.map(([k, t, d]) => `<button class="choice ${a.diet === k ? "on" : ""}" data-act="pick" data-key="diet" data-val="${k}"><b>${t}</b><span>${d}</span></button>`).join("")}</div>
      <h3 style="margin-top:18px">Cuisines you enjoy</h3>
      <div class="chips">${REGIONS.map((r) => `<button class="chip ${(a.cuisine || []).includes(r) ? "on" : ""}" data-act="multi" data-key="cuisine" data-val="${r}">${r}</button>`).join("")}</div>
      <h3 style="margin-top:18px">Meals a day</h3>
      <div class="chips">${[[3, "3 meals"], [4, "3 meals + snack"], [5, "3 meals + 2 snacks"]].map(([n, l]) => `<button class="chip ${Number(a.meals_per_day) === n ? "on" : ""}" data-act="pick" data-key="meals_per_day" data-val="${n}">${l}</button>`).join("")}</div>`,
    check: (a) => a.diet ? "" : "Pick your diet type.",
  },
  {
    title: "Any health conditions?", sub: "These tighten sugar, salt, fat or protein targets and change which foods we suggest.",
    render: (a) => `
      <div class="chips">${CONDITIONS.map(([k, l]) => `<button class="chip ${(a.conditions || []).includes(k) ? "on" : ""}" data-act="multi" data-key="conditions" data-val="${k}">${l}</button>`).join("")}
      <button class="chip ${(a.conditions || []).length ? "" : "on"}" data-act="noconditions">None</button></div>
      <p class="muted small" style="margin-top:14px">FitDhaba gives general guidance from ICMR-NIN and WHO. It is not medical advice; follow your doctor's diet plan if you have one.</p>`,
    check: () => "",
  },
  {
    title: "Food likes and dislikes", sub: "Separate items with commas. The planner favours likes and never suggests dislikes or allergens.",
    render: (a) => `
      <div class="stack">
        <label class="field"><span>Foods you love</span><input class="input" placeholder="e.g. idli, rajma, paneer, curd rice" data-input="set" data-key="likes" value="${esc(a.likes)}"></label>
        <label class="field"><span>Foods you dislike</span><input class="input" placeholder="e.g. karela, mushroom" data-input="set" data-key="dislikes" value="${esc(a.dislikes)}"></label>
        <label class="field"><span>Allergies or intolerances</span><input class="input" placeholder="e.g. peanut, lactose" data-input="set" data-key="allergies" value="${esc(a.allergies)}"></label>
      </div>`,
    check: () => "",
  },
];

function viewWizard(name) {
  const editing = name === "profile";
  if (!S.draft || S.draft._for !== name) {
    const a = { ...(S.me.answers || {}) };
    for (const k of ["likes", "dislikes", "allergies"]) if (Array.isArray(a[k])) a[k] = a[k].join(", ");
    S.draft = { name: S.me.user.name, gender: "female", goal: "", pace: "normal", activity: "", diet: "",
      cuisine: [], conditions: [], meals_per_day: 4, likes: "", dislikes: "", allergies: "", ...a, _for: name };
    S.step = 0;
  }
  const a = S.draft;
  const draw = (focusKey) => {
    const done = S.step >= WIZ.length;
    const step = WIZ[S.step];
    app.innerHTML = `
      <div class="wizard">
        <div class="steps-bar">${WIZ.map((_, i) => `<i class="${i <= S.step ? "done" : ""}"></i>`).join("")}<i class="${done ? "done" : ""}"></i></div>
        <div class="card">
          ${done ? summary() : `
            <p class="muted small">${editing ? "Edit profile" : "Getting to know you"} · step ${S.step + 1} of ${WIZ.length}</p>
            <h1>${step.title}</h1><p class="muted">${step.sub}</p>
            <div style="margin-top:18px">${step.render(a)}</div>
            <div class="error" id="wizErr" hidden style="margin-top:14px"></div>
            <div class="wizard-nav">
              <button class="btn ghost" data-act="back" ${S.step === 0 && !editing ? "style=visibility:hidden" : ""}>${S.step === 0 ? "Cancel" : "Back"}</button>
              <button class="btn primary" data-act="next">${S.step === WIZ.length - 1 ? (editing ? "Save changes" : "See my targets") : "Continue"}</button>
            </div>`}
        </div>
      </div>`;
    if (focusKey) { const el = $(`[data-key="${focusKey}"]`); if (el) { el.focus(); el.setSelectionRange?.(el.value.length, el.value.length); } }
  };
  const summary = () => {
    const t = S.me.targets || {};
    const weeks = S.me.weeks_to_goal;
    return `
      <span class="badge green">Profile saved</span>
      <h1 style="margin-top:10px">Your daily targets, ${esc(S.me.user.name.split(" ")[0])}</h1>
      <p class="muted">Based on ICMR-NIN 2020 and WHO guidance for ${esc(label(GOALS, a.goal).toLowerCase())}${(a.conditions || []).length ? " with " + a.conditions.map((c) => label(CONDITIONS, c)).join(", ") : ""}.</p>
      <div class="target-grid" style="margin:16px 0">
        <div class="stat"><b>${t.calories}</b><span>kcal a day</span></div>
        <div class="stat"><b>${t.protein} g</b><span>protein</span></div>
        <div class="stat"><b>${t.carbs} g</b><span>carbs</span></div>
        <div class="stat"><b>${t.fat} g</b><span>fat</span></div>
        <div class="stat"><b>${t.fiber} g</b><span>fibre</span></div>
        <div class="stat"><b>${t.sodium} mg</b><span>sodium limit</span></div>
        <div class="stat"><b>${(t.water_ml / 1000).toFixed(1)} L</b><span>water</span></div>
        <div class="stat"><b>${t.bmi}</b><span>BMI · ${esc(t.bmi_category)}</span></div>
      </div>
      <p class="muted small">Maintenance is about ${t.tdee} kcal (BMR ${t.bmr} × activity).${weeks ? ` At this pace you could reach ${esc(a.target_weight_kg)} kg in about <b>${weeks} weeks</b>.` : ""} BMI uses Asian-Indian cut-offs (overweight from 23).</p>
      <div class="wizard-nav"><button class="btn ghost" data-act="restart">Edit answers</button>
        <a class="btn primary" href="#/today">Go to my dashboard</a></div>`;
  };
  S.handlers.set = (el) => { a[el.dataset.key] = el.type === "number" ? (el.value === "" ? "" : Number(el.value)) : el.value; };
  S.handlers.pick = (el) => {
    const v = el.dataset.val;
    a[el.dataset.key] = /^\d+$/.test(v) ? Number(v) : v;
    draw();
  };
  S.handlers.multi = (el) => {
    const list = new Set(a[el.dataset.key] || []);
    list.has(el.dataset.val) ? list.delete(el.dataset.val) : list.add(el.dataset.val);
    a[el.dataset.key] = [...list];
    draw();
  };
  S.handlers.noconditions = () => { a.conditions = []; draw(); };
  S.handlers.back = () => {
    if (S.step === 0) { S.draft = null; location.hash = "#/today"; return; }
    S.step -= 1; draw();
  };
  S.handlers.restart = () => { S.step = 0; draw(); };
  S.handlers.next = async (btn) => {
    const err = WIZ[S.step].check(a);
    if (err) { const box = $("#wizErr"); box.textContent = err; box.hidden = false; return; }
    if (S.step < WIZ.length - 1) { S.step += 1; draw(); return; }
    await busy(btn, async () => {
      const { _for, ...answers } = a;
      if (!["weight_loss", "muscle_gain"].includes(answers.goal)) answers.target_weight_kg = "";
      await api("/profile", { method: "PUT", body: answers });
      if (answers.name && answers.name !== S.me.user.name) await api("/me", { method: "PATCH", body: { name: answers.name } });
      S.me = await api("/me");
      paintAccount();
      if (editing) { toast("Profile saved. Targets updated."); }
      S.step = WIZ.length; draw();
    });
  };
  draw();
}

// --- Today -------------------------------------------------------------------------------------
const MEALS = ["breakfast", "lunch", "snack", "dinner"];
const defaultMeal = () => { const h = new Date().getHours(); return h < 11 ? "breakfast" : h < 15 ? "lunch" : h < 18 ? "snack" : "dinner"; };

function ring(value, target) {
  const pct = Math.min(1, target ? value / target : 0);
  const c = 2 * Math.PI * 86;
  const over = value > target * 1.05;
  return `<div class="ring"><svg width="200" height="200" viewBox="0 0 200 200" aria-hidden="true">
      <circle cx="100" cy="100" r="86" fill="none" stroke="var(--surface-2)" stroke-width="16"/>
      <circle cx="100" cy="100" r="86" fill="none" stroke="${over ? "var(--red)" : "var(--brand)"}" stroke-width="16" stroke-linecap="round"
        stroke-dasharray="${c}" stroke-dashoffset="${c * (1 - pct)}"/></svg>
    <div class="center"><div><b>${r0(value)}</b><span class="muted small">of ${r0(target)} kcal</span></div></div></div>`;
}

function bar(name, value, target, unit, limit = false) {
  const pct = target ? Math.min(100, (value / target) * 100) : 0;
  const over = limit && value > target;
  return `<div><div class="bar-label"><span>${name}${limit ? ' <span class="muted small">(limit)</span>' : ""}</span>
    <span><b>${r0(value)}</b> / ${r0(target)} ${unit}</span></div><div class="bar"><i class="${over ? "over" : ""}" style="width:${pct}%"></i></div></div>`;
}

async function viewToday() {
  const [d, frequent] = await Promise.all([api("/today"), api("/foods/frequent").catch(() => [])]);
  const t = d.targets, x = d.totals;
  const first = S.me.user.name.split(" ")[0];
  const hour = new Date().getHours();
  const greet = hour < 12 ? "Good morning" : hour < 17 ? "Good afternoon" : "Good evening";
  const cups = Math.round(t.water_ml / 250), filled = Math.round(d.water_ml / 250);
  app.innerHTML = `
    <div class="page-head"><div><h1>${greet}, ${esc(first)}</h1>
      <p class="muted">${new Date(d.day + "T00:00").toLocaleDateString("en-IN", { weekday: "long", day: "numeric", month: "long" })}</p></div>
      <div class="row"><a class="btn" href="#/plans">Plan my meals</a><a class="btn primary" href="#/coach">Ask the coach</a></div></div>
    <div class="grid cols-3">
      <div class="card span-2">
        <div class="hero-today">${ring(x.calories, t.calories)}
          <div class="bars">
            ${bar("Protein", x.protein, t.protein, "g")}
            ${bar("Carbs", x.carbs, t.carbs, "g")}
            ${bar("Fat", x.fat, t.fat, "g")}
            ${bar("Fibre", x.fiber, t.fiber, "g")}
            ${bar("Added sugar", x.sugar, t.sugar, "g", true)}
            ${bar("Sodium", x.sodium, t.sodium, "mg", true)}
          </div></div>
        <div class="mini-stats"><span>Remaining <b>${r0(d.remaining)} kcal</b></span><span>Burned <b>${r0(d.burned)} kcal</b></span>
          <span>Iron <b>${r1(x.iron)}</b>/${t.iron} mg</span><span>Calcium <b>${r0(x.calcium)}</b>/${t.calcium} mg</span></div>
      </div>
      <div class="card">
        <div class="card-head"><h3>Water</h3><span class="muted">${(d.water_ml / 1000).toFixed(2)} / ${(t.water_ml / 1000).toFixed(1)} L</span></div>
        <div class="water-cups">${Array.from({ length: cups }, (_, i) => `<i class="cup ${i < filled ? "full" : ""}"></i>`).join("")}</div>
        <div class="row"><button class="btn primary small" data-act="water" data-ml="250">+ 1 glass</button>
          <button class="btn small" data-act="water" data-ml="500">+ 500 ml</button>
          <button class="btn ghost small" data-act="water" data-ml="-250">Undo</button></div>
        ${d.tips && d.tips.length ? `<h3 style="margin-top:18px">Tips for today</h3><ul class="tips">${d.tips.map((tip) => `<li>${esc(tip)}</li>`).join("")}</ul>` : ""}
      </div>
      <div class="card span-2">
        <div class="card-head"><h3>Log food</h3>
          <div class="seg" id="logMode"><button class="on" data-act="logmode" data-mode="search">Search</button><button data-act="logmode" data-mode="text">Describe a meal</button></div></div>
        <div class="row" style="margin-bottom:10px"><span class="muted small">Add to</span>
          <select class="input" id="mealSel" style="width:auto">${MEALS.map((m) => `<option ${m === defaultMeal() ? "selected" : ""}>${m}</option>`).join("")}</select></div>
        <div id="logSearch">
          <input class="input" id="foodQ" placeholder="Search 1,800+ foods: dal, idli, paneer tikka, Maggi…" data-input="search" autocomplete="off">
          ${frequent.length ? `<div class="chips" style="margin-top:10px" id="quick"><span class="muted small" style="align-self:center">Quick add:</span>${frequent.slice(0, 6).map((f) => `<button class="chip" data-act="quick" data-id="${f.food_id}" data-grams="${f.grams}">${esc(f.name)}</button>`).join("")}</div>` : ""}
          <div class="results" id="results"></div>
        </div>
        <form data-form="parse" id="logText" hidden>
          <textarea class="input" name="text" placeholder="e.g. 2 rotis, a katori of dal and some cucumber raita" required></textarea>
          <div class="row" style="margin-top:10px"><button class="btn primary">Find these foods</button></div>
          <div id="parsed"></div>
        </form>
      </div>
      <div class="card">
        <div class="card-head"><h3>Meals today</h3></div>
        ${MEALS.map((m) => {
          const items = d.meals[m] || [];
          const kcal = items.reduce((s, e) => s + e.calories, 0);
          return `<div class="meal-block"><div class="meal-title"><b style="text-transform:capitalize">${m}</b><span class="muted small">${r0(kcal)} kcal</span></div>
            ${items.length ? items.map((e) => `<div class="entry"><div><div class="name">${esc(e.food_name)}</div>
              <div class="muted small">${r0(e.grams)} g · ${r0(e.calories)} kcal · ${r1(e.protein)} g protein</div></div>
              <button class="icon-btn" title="Remove" aria-label="Remove ${esc(e.food_name)}" data-act="unlog" data-id="${e.id}">✕</button></div>`).join("")
              : `<div class="muted small">Nothing yet</div>`}</div>`;
        }).join("")}
      </div>
    </div>`;

  let foods = [], timer;
  const meal = () => $("#mealSel").value;
  const showResults = () => {
    $("#results").innerHTML = foods.length ? foods.map((f, i) => `
      <div class="result" data-act="choose" data-i="${i}"><div><div><b>${esc(f.name)}</b> ${f.brand ? `<span class="muted small">${esc(f.brand)}</span>` : ""}</div>
        <div class="meta">${r0(f.calories * f.serving_g / 100)} kcal per ${esc(f.serving_label)} (${f.serving_g} g) · ${r1(f.protein * f.serving_g / 100)} g protein
        ${f.gi_band ? ` · ${f.gi_band} GI` : ""}${f.high_salt ? ' · <span class="badge red">high salt</span>' : ""}${f.high_sugar ? ' · <span class="badge red">high sugar</span>' : ""}</div></div>
        <span class="badge">${esc(f.source)}</span></div>`).join("") : `<div class="empty">No foods found. Try another word.</div>`;
  };
  S.handlers.search = (el) => {
    clearTimeout(timer);
    const q = el.value.trim();
    if (q.length < 2) { $("#results").innerHTML = ""; return; }
    timer = setTimeout(async () => { foods = await api("/foods?q=" + encodeURIComponent(q)); showResults(); }, 220);
  };
  S.handlers.choose = (el) => {
    const f = foods[Number(el.dataset.i)];
    $$(".result").forEach((r) => r.classList.remove("sel"));
    el.classList.add("sel");
    $(".portion")?.remove();
    el.insertAdjacentHTML("afterend", `<div class="portion"><div class="row">
      <input class="input" type="number" id="servings" value="1" min="0.25" step="0.25" style="width:90px" data-input="portion">
      <span>× ${esc(f.serving_label)} (${f.serving_g} g)</span><b id="portionKcal" style="margin-left:auto">${r0(f.calories * f.serving_g / 100)} kcal</b>
      <button class="btn primary small" data-act="addfood" data-i="${el.dataset.i}">Add to ${meal()}</button></div></div>`);
    $("#servings").focus();
  };
  S.handlers.portion = (el) => {
    const f = foods[Number($(".result.sel").dataset.i)];
    $("#portionKcal").textContent = r0(f.calories * f.serving_g / 100 * (Number(el.value) || 0)) + " kcal";
  };
  S.handlers.addfood = (btn) => busy(btn, async () => {
    const f = foods[Number(btn.dataset.i)];
    const servings = Number($("#servings").value);
    if (!(servings > 0 && servings <= 20)) { toast("Enter a portion between 0.25 and 20."); return; }
    await api("/log", { method: "POST", body: { food_id: f.id, servings, meal: meal() } });
    toast(`Added ${f.name} to ${meal()}`);
    route();
  });
  S.handlers.quick = (btn) => busy(btn, async () => {
    await api("/log", { method: "POST", body: { food_id: Number(btn.dataset.id), grams: Number(btn.dataset.grams), meal: meal() } });
    toast(`Added ${btn.textContent} to ${meal()}`);
    route();
  });
  S.handlers.unlog = (btn) => busy(btn, async () => { await api("/log/" + btn.dataset.id, { method: "DELETE" }); route(); });
  S.handlers.water = (btn) => busy(btn, async () => { await api("/water", { method: "POST", body: { ml: Number(btn.dataset.ml) } }); route(); });
  S.handlers.logmode = (btn) => {
    $$("#logMode button").forEach((b) => b.classList.toggle("on", b === btn));
    $("#logSearch").hidden = btn.dataset.mode !== "search";
    $("#logText").hidden = btn.dataset.mode !== "text";
  };
  let parsed = [];
  S.handlers.parse = (form) => busy($("button.primary", form), async () => {
    const res = await api("/log/parse", { method: "POST", body: { text: form.text.value } });
    parsed = res.items.filter((it) => it.matches.length);
    $("#parsed").innerHTML = parsed.length ? `
      <p class="muted small" style="margin:12px 0 6px">${res.used_ai ? "Read by Gemini." : "Read by the offline parser."} Check the matches, then add them.</p>
      ${parsed.map((it, i) => `<div class="row" style="margin-bottom:8px">
        <input class="input" type="number" min="0.25" step="0.25" value="${it.quantity}" id="pq${i}" style="width:80px">
        <select class="input" id="pm${i}" style="flex:1;min-width:200px">${it.matches.map((m) => `<option value="${m.id}">${esc(m.name)} · ${esc(m.serving_label)} (${m.serving_g} g, ${r0(m.calories * m.serving_g / 100)} kcal)</option>`).join("")}</select></div>`).join("")}
      <button class="btn primary" data-act="addparsed">Add all to ${meal()}</button>` : `<div class="empty">Couldn't match any foods. Try simpler names.</div>`;
  });
  S.handlers.addparsed = (btn) => busy(btn, async () => {
    for (let i = 0; i < parsed.length; i++) {
      const servings = Math.min(20, Math.max(0.25, Number($("#pq" + i).value) || 1));
      await api("/log", { method: "POST", body: { food_id: Number($("#pm" + i).value), servings, meal: meal() } });
    }
    toast(`Added ${parsed.length} item${parsed.length > 1 ? "s" : ""} to ${meal()}`);
    route();
  });
}

// --- Meal plans --------------------------------------------------------------------------------
const PROMPTS = ["High-protein South Indian, 3 days", "Low GI vegetarian dinners, no potato", "Quick breakfasts with oats and eggs",
  "Budget-friendly with millets and dal", "No onion or garlic, light on oil"];

function planHtml(p) {
  const t = p.targets || S.me.targets;
  const notes = (p.notes || "").trim();
  return `
    <div class="card-head"><div><h2>${esc(p.title || "Your meal plan")}</h2>
      <span class="muted small">${p.days.length} day${p.days.length > 1 ? "s" : ""} · ${esc(label(DIETS, p.preferences?.diet) || "")}
      ${p.notes_by ? ` · notes by ${p.notes_by === "template" ? "the planner" : esc(p.notes_by)}` : ""}</span></div>
      <div class="row">${p.id ? `<span class="badge green">Saved</span>` : `<button class="btn small" data-act="saveplan">Save plan</button>`}</div></div>
    ${notes ? `<div class="notes">${md(notes)}</div>` : ""}
    ${(p.insights || []).length ? `<div style="margin-top:12px"><b class="small">From your history</b><ul class="tips small">${p.insights.map((i) => `<li>${esc(i)}</li>`).join("")}</ul></div>` : ""}
    ${p.days.map((d) => `
      <div class="plan-day">
        <div class="card-head"><h3>Day ${d.day}</h3>
          <span class="small">${r0(d.totals.calories)} / ${t.calories} kcal · protein ${r0(d.totals.protein)} / ${t.protein} g · carbs ${r0(d.totals.carbs)} g · fat ${r0(d.totals.fat)} g · fibre ${r0(d.totals.fiber)} g</span></div>
        <div class="plan-meals">${d.meals.map((m, mi) => `
          <div class="plan-meal"><h4><span>${m.meal}</span><span class="muted small">${r0(m.totals.calories)} kcal</span></h4>
            ${m.items.map((it) => `<div class="plan-item">${esc(it.name)}
              <small>${it.servings} × ${esc(it.measure)} · ${it.grams} g · ${r0(it.calories)} kcal · ${r1(it.protein)} g protein${it.role === "protein boost" ? " · protein boost" : ""}</small></div>`).join("")}
            <button class="btn small" style="margin-top:8px" data-act="logmeal" data-day="${d.day - 1}" data-meal="${mi}">Log this ${m.meal}</button></div>`).join("")}</div>
      </div>`).join("")}`;
}

async function viewPlans() {
  const saved = await api("/plans");
  const a = S.me.answers;
  app.innerHTML = `
    <div class="page-head"><div><h1>Meal plans</h1><p class="muted">Built from 1,800+ Indian foods to hit ${S.me.targets.calories} kcal and ${S.me.targets.protein} g protein, for a ${esc(label(DIETS, a.diet).toLowerCase())} diet.</p></div></div>
    <div class="mode-cards">
      <form class="card" data-form="fromhistory">
        <h2>From my history</h2>
        <p class="muted">Uses the foods you log most and fixes the gaps in your last 4 weeks (protein, fibre, sugar, salt).</p>
        <div class="row"><label class="field"><span>Days</span><select class="input" name="days">${[1, 3, 5, 7].map((n) => `<option ${n === 3 ? "selected" : ""}>${n}</option>`).join("")}</select></label>
          <label class="field"><span>Meals a day</span><select class="input" name="meals">${[3, 4, 5].map((n) => `<option ${n === Number(a.meals_per_day || 4) ? "selected" : ""}>${n}</option>`).join("")}</select></label></div>
        <button class="btn primary" style="margin-top:14px">Build my plan</button>
      </form>
      <form class="card" data-form="custom">
        <h2>Custom plan</h2>
        <p class="muted">Ask for anything. The AI reads your request, the planner builds it, and the coach explains it.</p>
        <textarea class="input" name="request" placeholder="e.g. 3-day South Indian plan, high protein, no paneer, quick breakfasts" maxlength="800"></textarea>
        <div class="chips" style="margin:10px 0">${PROMPTS.map((p) => `<button type="button" class="chip" data-act="prompt">${p}</button>`).join("")}</div>
        <div class="row"><label class="field"><span>Days</span><select class="input" name="days">${[1, 2, 3, 5, 7].map((n) => `<option ${n === 3 ? "selected" : ""}>${n}</option>`).join("")}</select></label>
          <button class="btn primary" style="align-self:end">Suggest a plan</button></div>
      </form>
    </div>
    <div class="card" id="planOut" style="margin-top:18px" ${S.plan ? "" : "hidden"}>${S.plan ? planHtml(S.plan) : ""}</div>
    <div class="card" style="margin-top:18px"><div class="card-head"><h3>Saved plans</h3></div>
      ${saved.length ? saved.map((p) => `<div class="saved-plan"><div><b>${esc(p.title)}</b><div class="muted small">${p.kind === "history" ? "From history" : p.kind === "coach" ? "From the coach" : "Custom"} · ${esc(p.created_at.slice(0, 10))}${p.request ? " · " + esc(p.request.slice(0, 70)) : ""}</div></div>
        <div class="row"><button class="btn small" data-act="openplan" data-id="${p.id}">Open</button><button class="icon-btn" title="Delete plan" data-act="delplan" data-id="${p.id}">✕</button></div></div>`).join("")
        : `<div class="empty">No saved plans yet. Build one above.</div>`}
    </div>`;

  const show = async (p, reload = false) => {
    S.plan = p;
    if (reload) await viewPlans();
    const out = $("#planOut");
    out.hidden = false;
    out.innerHTML = planHtml(p);
    out.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  S.handlers.prompt = (el) => { const ta = $("textarea[name=request]"); ta.value = el.textContent; ta.focus(); };
  S.handlers.fromhistory = (form) => busy($("button.primary", form), async () => {
    await show(await api("/plans/from-history", { method: "POST", body: { days: Number(form.days.value), meals_per_day: Number(form.meals.value), save: true } }), true);
  });
  S.handlers.custom = (form) => busy($("button.primary", form), async () => {
    await show(await api("/plans/custom", { method: "POST", body: { request: form.request.value, days: Number(form.days.value), save: true } }), true);
  });
  S.handlers.openplan = (btn) => busy(btn, async () => show(await api("/plans/" + btn.dataset.id)));
  S.handlers.delplan = (btn) => busy(btn, async () => {
    await api("/plans/" + btn.dataset.id, { method: "DELETE" });
    if (S.plan && String(S.plan.id) === btn.dataset.id) S.plan = null;
    viewPlans();
  });
  S.handlers.saveplan = (btn) => busy(btn, async () => {
    const p = S.plan;
    const { id } = await api("/plans", { method: "POST", body: { title: p.title || "My plan", kind: p.kind || "custom", plan: p, notes: p.notes || "", request: p.request || "" } });
    p.id = id;
    toast("Plan saved");
    viewPlans();
  });
  S.handlers.logmeal = (btn) => busy(btn, async () => {
    const m = S.plan.days[Number(btn.dataset.day)].meals[Number(btn.dataset.meal)];
    const slot = MEALS.includes(m.meal) ? m.meal : "snack";
    for (const it of m.items) await api("/log", { method: "POST", body: { food_id: it.food_id, grams: it.grams, meal: slot } });
    toast(`Logged ${m.items.length} items to today's ${slot}`);
  });
}

// --- Tracker -----------------------------------------------------------------------------------
const pretty = (s) => s.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());

async function viewTracker() {
  const p = await api("/progress");
  const t = S.me.targets;
  const goalSet = p.goal_kg != null && p.goal_kg !== p.start_kg;
  const activePct = Math.min(100, (p.active_minutes_week / 150) * 100);
  app.innerHTML = `
    <div class="page-head"><div><h1>Fitness tracker</h1><p class="muted">Weight, workouts and streaks. Milestones light up as you reach them.</p></div></div>
    <div class="grid cols-3">
      <div class="card span-2">
        <div class="card-head"><h3>Weight</h3>
          <div class="row small"><span>Now <b>${p.current_kg ?? "–"} kg</b></span>${goalSet ? `<span>Goal <b>${p.goal_kg} kg</b></span><span class="badge green">${p.progress_pct}% there</span>` : ""}
          <span>BMI <b>${p.bmi ?? "–"}</b></span>${p.weeks_to_goal ? `<span class="muted">~${p.weeks_to_goal} weeks to go</span>` : ""}</div></div>
        <div class="chart-wrap"><canvas id="wChart" aria-label="Weight over time"></canvas></div>
        ${goalSet ? `<div class="milestones"><span class="fill" style="width:calc((100% - 16px) * ${Math.max(0, Math.min(100, p.progress_pct)) / 100})"></span>
          ${p.markers.map((m) => `<div class="ms ${m.reached ? "reached" : ""}"><i></i><b>${m.weight_kg} kg</b>${esc(m.label.replace(" of goal", ""))}${m.reached && m.day ? `<br>${esc(m.day.slice(5))}` : ""}</div>`).join("")}</div>`
          : `<p class="muted small">Set a target weight in your profile to see milestone markers.</p>`}
      </div>
      <div class="card">
        <h3>Log weight</h3>
        <form data-form="weight" class="stack">
          <div class="fields"><label class="field"><span>Weight (kg)</span><input class="input" name="weight" type="number" step="0.1" min="25" max="300" required value="${p.current_kg ?? ""}"></label>
            <label class="field"><span>Waist (cm)</span><input class="input" name="waist" type="number" step="0.5" min="40" max="200" placeholder="optional"></label></div>
          <button class="btn primary">Save today's weight</button>
        </form>
        <div style="margin-top:14px">${p.weights.slice(-5).reverse().map((w) => `<div class="entry"><span>${esc(w.day)}</span><span><b>${w.weight_kg} kg</b>${w.waist_cm ? ` · ${w.waist_cm} cm` : ""}
          <button class="icon-btn" title="Delete" data-act="delweight" data-id="${w.id}">✕</button></span></div>`).join("")}</div>
      </div>
      <div class="card">
        <h3>Log a workout</h3>
        <form data-form="workout" class="stack">
          <label class="field"><span>Activity</span><select class="input" name="activity">${p.activities.map((x) => `<option value="${x}">${pretty(x)}</option>`).join("")}</select></label>
          <label class="field"><span>Minutes</span><input class="input" name="minutes" type="number" min="1" max="600" value="30" required></label>
          <button class="btn primary">Add workout</button>
        </form>
        <p class="muted small">Calories use Compendium MET values × your weight.</p>
      </div>
      <div class="card">
        <div class="card-head"><h3>This week</h3><span class="muted small">${r0(p.burned_week)} kcal burned</span></div>
        <div class="bar-label"><span>Active minutes</span><span><b>${r0(p.active_minutes_week)}</b> / 150 (WHO)</span></div>
        <div class="bar"><i style="width:${activePct}%;background:var(--green)"></i></div>
        <div style="margin-top:10px">${p.workouts_week.length ? p.workouts_week.map((w) => `<div class="entry"><div><b>${pretty(w.activity)}</b><div class="muted small">${esc(w.day)} · ${r0(w.minutes)} min</div></div>
          <span>${r0(w.calories)} kcal <button class="icon-btn" title="Delete" data-act="delworkout" data-id="${w.id}">✕</button></span></div>`).join("") : `<div class="muted small">No workouts this week yet.</div>`}</div>
      </div>
      <div class="card">
        <div class="card-head"><h3>Achievements</h3><span class="muted small">${p.streak}-day streak</span></div>
        <div class="badges">${p.badges.length ? p.badges.map((b) => `<span>${esc(b)}</span>`).join("") : `<span style="background:var(--surface-2);color:var(--muted)">Log meals 3 days in a row for your first badge</span>`}</div>
        <div class="mini-stats"><span>Days on calorie target <b>${p.days_on_target}</b></span><span>Workout days this month <b>${p.workout_days_month}</b></span></div>
      </div>
      <div class="card span-2">
        <div class="card-head"><h3>Last 4 weeks of eating</h3><span class="muted small">Green = within 10% of ${t.calories} kcal, amber = over</span></div>
        <div class="heat">${p.calorie_history.slice(-28).map((d) => {
          const r = d.calories / t.calories;
          const cls = !d.calories ? "" : r > 1.1 ? "over" : r >= 0.9 ? "l3" : r >= 0.6 ? "l2" : "l1";
          return `<i class="${cls}" title="${esc(d.day)}: ${r0(d.calories)} kcal, ${r0(d.protein)} g protein"></i>`;
        }).join("")}</div>
      </div>
    </div>`;
  drawWeightChart(p);
  S.handlers.weight = (form) => busy($("button.primary", form), async () => {
    await api("/weight", { method: "POST", body: { weight_kg: Number(form.weight.value), waist_cm: form.waist.value ? Number(form.waist.value) : null } });
    S.me = await api("/me");
    toast("Weight saved");
    route();
  });
  S.handlers.workout = (form) => busy($("button.primary", form), async () => {
    const w = await api("/workouts", { method: "POST", body: { activity: form.activity.value, minutes: Number(form.minutes.value) } });
    toast(`${pretty(w.activity)}: ${w.calories} kcal burned`);
    route();
  });
  S.handlers.delweight = (b) => busy(b, async () => { await api("/weight/" + b.dataset.id, { method: "DELETE" }); route(); });
  S.handlers.delworkout = (b) => busy(b, async () => { await api("/workouts/" + b.dataset.id, { method: "DELETE" }); route(); });
}

function drawWeightChart(p) {
  const canvas = $("#wChart");
  if (!canvas) return;
  if (!window.Chart) { setTimeout(() => drawWeightChart(p), 200); return; }
  const css = getComputedStyle(document.documentElement);
  const brand = css.getPropertyValue("--brand").trim(), green = css.getPropertyValue("--green").trim();
  const muted = css.getPropertyValue("--muted").trim(), line = css.getPropertyValue("--line").trim();
  const labels = p.weights.map((w) => w.day);
  if (labels.length === 1) labels.push(labels[0]);
  const data = p.weights.map((w) => w.weight_kg);
  if (data.length === 1) data.push(data[0]);
  const flat = (v) => labels.map(() => v);
  const datasets = [{ label: "Weight (kg)", data, borderColor: brand, backgroundColor: brand, tension: 0.3, pointRadius: 4, borderWidth: 3 }];
  if (p.goal_kg != null && p.goal_kg !== p.start_kg) {
    datasets.push({ label: `Goal ${p.goal_kg} kg`, data: flat(p.goal_kg), borderColor: green, borderDash: [6, 6], pointRadius: 0, borderWidth: 2 });
    for (const m of p.markers.slice(1, -1)) {
      datasets.push({ label: m.label, data: flat(m.weight_kg), borderColor: m.reached ? green : line, borderDash: [2, 4], pointRadius: 0, borderWidth: 1 });
    }
  }
  S.chart = new Chart(canvas, {
    type: "line",
    data: { labels, datasets },
    options: {
      maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      plugins: { legend: { labels: { color: muted, boxWidth: 14, filter: (i) => i.datasetIndex < 2 } } },
      scales: { x: { ticks: { color: muted, maxTicksLimit: 8 }, grid: { color: line } },
        y: { ticks: { color: muted }, grid: { color: line } } },
    },
  });
}

// --- AI coach ----------------------------------------------------------------------------------
const ASK = ["How much protein do I still need today?", "Log 2 idli and sambar for breakfast", "Make me a 1-day high-protein veg plan",
  "Is poha good for diabetes?", "I walked for 40 minutes", "What should I eat for dinner?"];

const AGENT_ICON = { nutritionist: "🥗", meal_planner: "📅", food_logger: "📝", fitness_coach: "🏃", supervisor: "🧭" };
const agentName = (a) => (AGENT_ICON[a.agent] || "🤖") + " " + esc(a.label || a.agent);

function msgHtml(m) {
  if (m.role === "user") return `<div class="msg user">${esc(m.content)}</div>`;
  const meta = m.meta || {};
  const steps = meta.steps || [];
  const sources = meta.sources || [];
  const agents = meta.agents || [];
  const labels = Object.fromEntries(agents.map((a) => [a.agent, a.label]));
  return `<div class="msg assistant">
    ${agents.length ? `<div class="agent-route" title="${esc(agents[0].by || "supervisor")}">${agents.map((a) => `<span class="agent-chip" title="${esc(a.reason)}">${agentName(a)}</span>`).join('<span class="muted">→</span>')}</div>` : ""}
    ${md(m.content)}
    ${agents.length ? `<details><summary>How the agents split this</summary>${agents.map((a, i) => `<pre>${i + 1}. ${esc(a.label)}: ${esc(a.reason || "")}</pre>`).join("")}<pre>Routed by ${esc(agents[0].by || "supervisor")}</pre></details>` : ""}
    ${steps.length ? `<details><summary>${steps.length} tool call${steps.length > 1 ? "s" : ""}: ${[...new Set(steps.map((s) => s.tool))].join(", ")}</summary>
      ${steps.map((s) => `<pre>${s.agent ? `[${esc(labels[s.agent] || s.agent)}] ` : ""}${esc(s.tool)}(${esc(JSON.stringify(s.args))})\n→ ${esc(String(s.result).slice(0, 220))}</pre>`).join("")}</details>` : ""}
    ${sources.length ? `<details><summary>${sources.length} sources from the knowledge base</summary>${sources.map((s) => `<pre>${esc(s.source)} (score ${r1(s.score * 10) / 10})\n${esc(s.text.slice(0, 200))}</pre>`).join("")}</details>` : ""}
    ${meta.model ? `<div class="muted small" style="margin-top:6px">${esc(meta.model)}${meta.seconds ? ` · ${meta.seconds}s` : ""}</div>` : ""}
    ${m.plan ? `<button class="btn small" style="margin-top:8px" data-act="openchatplan">Open this plan</button>` : ""}</div>`;
}

async function viewCoach() {
  const history = await api("/coach/history");
  app.innerHTML = `
    <div class="card chat">
      <div class="card-head"><div><h2>AI coach</h2><span class="muted small">A team of LangGraph agents: a supervisor sends each message to the 🥗 Nutritionist, 📅 Meal planner, 📝 Food logger or 🏃 Fitness coach.</span></div>
        <button class="btn ghost small" data-act="clearchat">Clear chat</button></div>
      <div class="chat-log" id="chatLog">${history.length ? history.map(msgHtml).join("") :
        `<div class="empty"><h3>Namaste, ${esc(S.me.user.name.split(" ")[0])} 👋</h3><p>Ask about food, your targets, or tell me what you ate and I'll log it.</p></div>`}</div>
      <div class="suggest">${ASK.map((q) => `<button class="chip" data-act="ask">${q}</button>`).join("")}</div>
      <form class="chat-form" data-form="chat"><input class="input" name="q" placeholder="Ask anything, or say what you ate…" autocomplete="off" maxlength="1500" required>
        <button class="btn primary">Send</button></form>
    </div>`;
  const log = $("#chatLog");
  log.scrollTop = log.scrollHeight;
  let lastPlan = null;
  const send = async (text) => {
    if (!text.trim()) return;
    $(".empty", log)?.remove();
    log.insertAdjacentHTML("beforeend", msgHtml({ role: "user", content: text }) + `<div class="msg assistant typing" id="typing">🧭 Supervisor is routing your message</div>`);
    log.scrollTop = log.scrollHeight;
    const btn = $(".chat-form button");
    btn.disabled = true;
    try {
      const r = await api("/coach/chat", { method: "POST", body: { message: text } });
      $("#typing")?.remove();
      if (r.plan) lastPlan = { ...r.plan, title: "Plan from the coach", id: r.saved_plan_id || null, kind: "coach" };
      log.insertAdjacentHTML("beforeend", msgHtml({ role: "assistant", content: r.answer, plan: r.plan, meta: { steps: r.steps, sources: r.sources, model: r.model, seconds: r.seconds, agents: r.agents } }));
      if ((r.steps || []).some((s) => /^log_|remove_/.test(s.tool))) S.me = await api("/me");
    } catch (e) {
      $("#typing")?.remove();
      log.insertAdjacentHTML("beforeend", `<div class="msg assistant error">${esc(e.message)}</div>`);
    } finally { btn.disabled = false; log.scrollTop = log.scrollHeight; }
  };
  S.handlers.chat = (form) => { const q = form.q.value; form.q.value = ""; send(q); };
  S.handlers.ask = (el) => send(el.textContent);
  S.handlers.clearchat = async () => { await api("/coach/history", { method: "DELETE" }); viewCoach(); };
  S.handlers.openchatplan = () => { if (lastPlan) { S.plan = lastPlan; location.hash = "#/plans"; } };
}

// --- Settings ----------------------------------------------------------------------------------
async function viewSettings() {
  const status = await api("/status").catch(() => null);
  const theme = store.get("fd_theme") || "system";
  const u = S.me.user;
  app.innerHTML = `
    <div class="page-head"><div><h1>Settings</h1><p class="muted">Manage your FitDhaba account.</p></div></div>
    <div class="grid cols-2">
      <div class="card">
        <div class="row" style="margin-bottom:14px"><div class="avatar big" style="margin:0;background:${esc(u.avatar_color)}">${esc(initials(u.name))}</div>
          <div><h2 style="margin:0">${esc(u.name)}</h2><div class="muted">${esc(u.email)}</div></div></div>
        <form data-form="rename" class="stack"><label class="field"><span>Name</span><input class="input" name="name" value="${esc(u.name)}" required maxlength="120"></label>
          <button class="btn">Update name</button></form>
        <p style="margin-top:16px"><a class="btn" href="#/profile">Edit diet, goals and health answers</a></p>
      </div>
      <div class="card">
        <h3>Change password</h3>
        <form data-form="password" class="stack">
          <label class="field"><span>Current password</span><input class="input" name="current" type="password" autocomplete="current-password" required></label>
          <label class="field"><span>New password</span><input class="input" name="next" type="password" minlength="8" autocomplete="new-password" required></label>
          <button class="btn">Change password</button></form>
      </div>
      <div class="card">
        <h3>Appearance</h3>
        <div class="seg">${["system", "light", "dark"].map((t) => `<button class="${theme === t ? "on" : ""}" data-act="theme" data-theme="${t}">${pretty(t)}</button>`).join("")}</div>
        <h3 style="margin-top:20px">Your data</h3>
        <p class="muted small">Download everything: profile, food logs, weights, workouts, plans and chats.</p>
        <button class="btn" data-act="export">Export my data (JSON)</button>
      </div>
      <div class="card">
        <h3>About this app</h3>
        ${status ? `<p class="small">AI agent: <b>${status.agentic ? "on" : "offline mode"}</b> · ${esc((status.llm || []).join(", "))}<br>
          RAG: ${status.rag.foods.documents} foods + ${status.rag.knowledge.documents} guideline passages in ${esc(status.rag.vector_store)} (${esc(status.rag.knowledge.embedding)})<br>
          Framework: ${esc(status.framework)} · Database: ${esc(status.database)}</p>` : ""}
        <h3 style="margin-top:20px;color:var(--red)">Delete account</h3>
        <p class="muted small">This permanently deletes your account and all your data. Type DELETE to confirm.</p>
        <form data-form="delete" class="row"><input class="input" name="confirm" placeholder="DELETE" style="width:140px" autocomplete="off"><button class="btn danger">Delete account</button></form>
      </div>
    </div>`;
  S.handlers.rename = (f) => busy($("button", f), async () => {
    await api("/me", { method: "PATCH", body: { name: f.name.value } });
    S.me = await api("/me"); paintAccount(); toast("Name updated"); viewSettings();
  });
  S.handlers.password = (f) => busy($("button", f), async () => {
    await api("/me", { method: "PATCH", body: { current_password: f.current.value, new_password: f.next.value } });
    f.reset(); toast("Password changed");
  });
  S.handlers.theme = (b) => { store.set("fd_theme", b.dataset.theme); applyTheme(); viewSettings(); };
  S.handlers.export = (b) => busy(b, async () => {
    const data = await api("/me/export");
    const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
    const link = Object.assign(document.createElement("a"), { href: url, download: "fitdhaba-export.json" });
    document.body.append(link); link.click(); link.remove(); URL.revokeObjectURL(url);
  });
  S.handlers.delete = (f) => {
    if (f.confirm.value.trim() !== "DELETE") { toast("Type DELETE to confirm."); return; }
    busy($("button", f), async () => { await api("/me", { method: "DELETE" }); toast("Account deleted"); signOut(); });
  };
}

route();
