// Transactional email for sign-up verification and password reset. Real SMTP only: when no mail server is configured the send
// FAILS (and the user sees an error) instead of pretending the email went out.
import nodemailer, { type Transporter } from "nodemailer";
import type { MailConfig } from "./config.js";

export type Mail = { to: string; subject: string; text: string; html: string };

const escape = (s: string) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);

/** One layout for every email: a heading, a sentence, a button and the plain link. */
export function render(opts: { heading: string; body: string; action: string; url: string; footer: string }): Pick<Mail, "text" | "html"> {
  const text = `${opts.heading}\n\n${opts.body}\n\n${opts.action}: ${opts.url}\n\n${opts.footer}\n`;
  const html = `<!doctype html><html><body style="font-family:Arial,sans-serif;background:#f6f7f9;padding:24px">
<div style="max-width:520px;margin:auto;background:#fff;border-radius:8px;padding:28px;color:#0f172a">
<h1 style="font-size:20px;margin:0 0 12px">${escape(opts.heading)}</h1>
<p style="font-size:14px;line-height:1.5">${escape(opts.body)}</p>
<p><a href="${escape(opts.url)}" style="display:inline-block;background:#0f172a;color:#fff;padding:10px 18px;border-radius:6px;text-decoration:none;font-size:14px">${escape(opts.action)}</a></p>
<p style="font-size:12px;color:#64748b;word-break:break-all">${escape(opts.url)}</p>
<p style="font-size:12px;color:#64748b">${escape(opts.footer)}</p></div></body></html>`;
  return { text, html };
}

export function verificationMail(to: string, url: string): Mail {
  return { to, subject: "Verify your email address", ...render({
    heading: "Confirm your email", body: "Confirm this address to finish creating your Google Ads AI Agent account.",
    action: "Verify email", url, footer: "If you did not sign up, ignore this email. The link expires in 24 hours." }) };
}

export function resetMail(to: string, url: string): Mail {
  return { to, subject: "Reset your password", ...render({
    heading: "Reset your password", body: "Someone asked to reset the password for this account. Use the button to choose a new one.",
    action: "Choose a new password", url, footer: "If this was not you, ignore this email: your password stays the same. The link expires in 1 hour." }) };
}

export class Mailer {
  private transport: Transporter | null;
  constructor(private readonly config: MailConfig) {
    this.transport = config
      ? nodemailer.createTransport({ host: config.host, port: config.port, secure: config.secure,
          auth: config.user ? { user: config.user, pass: config.password } : undefined })
      : null;
  }

  get configured(): boolean {
    return this.transport !== null;
  }

  async send(mail: Mail): Promise<void> {
    if (!this.transport || !this.config) {
      throw new Error("Email is not configured (SMTP_HOST): verification and password-reset emails cannot be sent");
    }
    await this.transport.sendMail({ from: this.config.from, ...mail });
  }
}
