"use strict";

const { api, google: googleClient, login, signup } = document.body.dataset;
const signingUp = location.pathname === signup;
const byId = (id) => document.getElementById(id);
const account = byId("account");
const linking = byId("link-account");
const signOut = byId("sign-out");
const heading = byId("heading");
let googleCredential = null;
let signedIn = false;
let busy = false;
let expiryTimer;
let sessionVersion = 0;

function message(id, text = "") {
  const el = byId(id);
  el.textContent = text;
  el.hidden = !text;
}

function showAccountForm() {
  signOut.hidden = true;
  googleCredential = null;
  linking.reset();
  linking.hidden = true;
  account.hidden = false;
  byId("alternative").hidden = false;
  byId("switch").hidden = false;
  heading.textContent = signingUp ? "Create account" : "Sign in";
  message("notice");
  message("error");
}

async function restoreSession() {
  const version = sessionVersion;
  const response = await fetch(api + "/me", { cache: "no-store" });
  if (response.status === 401) {
    if (signedIn && !signOut.disabled && version === sessionVersion) location.replace(login + "?expired=1");
    return false;
  }
  if (!response.ok) throw new Error("Could not check your session. Please try again.");
  const user = await response.json();
  if (version !== sessionVersion) return false;
  signedIn = true;
  signOut.hidden = false;
  googleCredential = null;
  account.reset();
  linking.reset();
  for (const id of ["account", "alternative", "link-account", "switch"]) byId(id).hidden = true;
  message("error");
  message("notice");
  heading.textContent = "Signed in as " + user.username;
  heading.focus();
  clearTimeout(expiryTimer);
  const expires = Number(response.headers.get("X-Session-Expires")) * 1000;
  const serverTime = Date.parse(response.headers.get("Date")) || Date.now();
  expiryTimer = setTimeout(() => {
    restoreSession().catch(() => {
      if (signedIn && !signOut.disabled && version === sessionVersion) location.replace(login + "?expired=1");
    });
  }, Math.max(1000, expires - serverTime));
  return true;
}

async function post(path, data, json = true) {
  const response = await fetch(api + path, {
    method: "POST",
    headers: json ? { "Content-Type": "application/json" } : {},
    body: json ? JSON.stringify(data) : data,
  });
  if (response.ok) return;
  const { detail } = await response.json();
  if (response.status === 409 && detail?.code === "password_required") {
    return detail;
  }
  if (Array.isArray(detail)) {
    const field = detail[0].loc.at(-1);
    throw new Error(field + " — " + detail[0].msg);
  }
  throw new Error(typeof detail === "string" ? detail : "Could not sign in. Please try again.");
}

async function submit(operation) {
  if (busy || signedIn) return;
  busy = true;
  message("error");
  const buttons = document.querySelectorAll("form button");
  buttons.forEach((button) => { button.disabled = true; });
  try {
    await operation();
  } catch (error) {
    message("error", error instanceof TypeError ? "Connection interrupted. Please try again." : error.message);
  } finally {
    busy = false;
    buttons.forEach((button) => { button.disabled = false; });
  }
}

signOut.addEventListener("click", async () => {
  signOut.disabled = true;
  message("error");
  try {
    await post("/logout");
    // Ignore session checks that started before the cookie was cleared.
    sessionVersion++;
    clearTimeout(expiryTimer);
    signedIn = false;
    showAccountForm();
    byId("identifier").focus();
  } catch {
    message("error", "Could not sign out. Please try again.");
  } finally {
    signOut.disabled = false;
  }
});

account.addEventListener("submit", (event) => {
  event.preventDefault();
  submit(async () => {
    const values = Object.fromEntries(new FormData(account));
    if (signingUp) {
      await post("/register", values);
      account.reset();
      account.hidden = true;
      byId("alternative").hidden = true;
      heading.textContent = "Check your email";
      message("notice", "Open the verification link sent to " + values.email + " to finish signing up.");
      heading.focus();
      return;
    }
    const credentials = new URLSearchParams({ username: values.username, password: values.password });
    await post("/session", credentials, false);
    if (!await restoreSession()) throw new Error("Allow cookies to stay signed in.");
  });
});

function googleSignIn(credential, password) {
  return submit(async () => {
    const link = await post("/google", { credential, password });
    if (link) {
      googleCredential = credential;
      account.hidden = true;
      account.reset();
      byId("alternative").hidden = true;
      byId("switch").hidden = true;
      linking.hidden = false;
      linking.elements.username.value = link.username;
      heading.textContent = "Link your account";
      message("notice", "Enter the password for " + link.username + " to use Google with your existing account.");
      byId("link-password").focus();
      return;
    }
    if (!await restoreSession()) throw new Error("Allow cookies to stay signed in.");
  });
}

linking.addEventListener("submit", (event) => {
  event.preventDefault();
  googleSignIn(googleCredential, byId("link-password").value);
});
byId("cancel").addEventListener("click", () => {
  showAccountForm();
  byId("identifier").focus();
});

for (const form of [account, linking]) {
  form.addEventListener("invalid", (event) => {
    const input = event.target;
    input.setAttribute("aria-invalid", "true");
    const firstInvalid = form.querySelector(":invalid");
    message("error", firstInvalid.labels[0].textContent + " — " + firstInvalid.validationMessage);
  }, true);
  form.addEventListener("input", (event) => {
    event.target.removeAttribute("aria-invalid");
    message("error");
  });
}

function loadGoogle() {
  if (!googleClient) return;
  message("google-status", "Loading Google sign-in…");
  const unavailable = () => message("google-status", "Google sign-in is currently unavailable.");
  const timeout = setTimeout(unavailable, 8000);
  const sdk = document.createElement("script");
  sdk.src = "https://accounts.google.com/gsi/client";
  sdk.onload = () => {
    clearTimeout(timeout);
    try {
      const googleId = window.google.accounts.id;
      googleId.initialize({ client_id: googleClient, callback: ({ credential }) => googleSignIn(credential) });
      const width = Math.max(200, Math.min(400, account.clientWidth));
      googleId.renderButton(byId("google-button"), { theme: "outline", size: "large", text: "continue_with", width });
      byId("google-offline").hidden = true;
      message("google-status");
    } catch {
      unavailable();
    }
  };
  sdk.onerror = () => { clearTimeout(timeout); unavailable(); };
  document.head.append(sdk);
}

const query = new URLSearchParams(location.search);
if (query.has("expired")) message("notice", "Your session expired. Sign in again.");
restoreSession().catch(() => message("error", "Could not check your session. Try signing in again."));
loadGoogle();
window.addEventListener("pageshow", (event) => {
  if (event.persisted) location.reload();
});
document.addEventListener("visibilitychange", () => {
  if (signedIn && !document.hidden) restoreSession().catch(() => {});
});
