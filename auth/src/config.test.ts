import { test } from "node:test";
import assert from "node:assert/strict";
import { loadConfig, toPgUrl } from "./config.js";
import { render, resetMail, verificationMail } from "./mailer.js";

test("SQLAlchemy URLs become node-postgres URLs, query string kept", () => {
  assert.equal(toPgUrl("postgresql+psycopg://a:b@h:5432/db?sslmode=require"), "postgresql://a:b@h:5432/db?sslmode=require");
  assert.equal(toPgUrl("postgresql://a@h/db"), "postgresql://a@h/db");
});

test("a short secret is refused", () => {
  process.env.DATABASE_URL = "postgresql://x@y/z";
  process.env.BETTER_AUTH_SECRET = "short";
  delete process.env.APP_SECRET_KEY;
  assert.throws(() => loadConfig(), /at least 32/);
});

test("Google sign-in is off unless both client id and secret are set; the dev mail catcher is never used in production", () => {
  process.env.BETTER_AUTH_SECRET = "x".repeat(40);
  process.env.GOOGLE_CLIENT_ID = "id.apps.googleusercontent.com";
  delete process.env.GOOGLE_CLIENT_SECRET;
  delete process.env.SMTP_HOST;
  process.env.MAIL_DEV_HOST = "mailpit:1025";
  process.env.APP_ENV = "development";
  let c = loadConfig();
  assert.equal(c.google, null);
  assert.equal(c.mail?.host, "mailpit");
  process.env.APP_ENV = "production";
  process.env.APP_URL = "https://app.example.com";
  process.env.SMTP_HOST = "smtp.example.com";
  c = loadConfig();
  assert.equal(c.secureCookies, true);
  assert.equal(c.mail?.host, "smtp.example.com");
  delete process.env.SMTP_HOST;
  assert.throws(() => loadConfig(), /SMTP_HOST/);  // production without a mail server is refused at startup
  process.env.SMTP_HOST = "smtp.example.com";
  process.env.APP_URL = "http://localhost:5173";
  assert.throws(() => loadConfig(), /APP_URL/);
  delete process.env.APP_URL;
  process.env.APP_ENV = "development";
});

test("email bodies escape HTML and always carry the plain link", () => {
  const m = render({ heading: "<b>", body: "a & b", action: "Go", url: "https://x/y?a=1&b=2", footer: "f" });
  assert.ok(m.html.includes("&lt;b&gt;") && m.html.includes("a &amp; b"));
  assert.ok(m.text.includes("https://x/y?a=1&b=2"));
  assert.equal(verificationMail("u@x.io", "https://v").to, "u@x.io");
  assert.match(resetMail("u@x.io", "https://r").subject, /Reset/);
});
