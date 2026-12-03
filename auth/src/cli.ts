// Operator commands (run inside the auth container):
//   node dist/cli.js check-schema                 Better Auth's migration planner against the database (exit 1 if anything is missing)
//   node dist/cli.js set-password <email>         set/replace an EXISTING user's password (read from AUTH_NEW_PASSWORD or stdin)
//                                                 and mark the email verified; used to give pre-Better-Auth users a password
import { createInterface } from "node:readline/promises";
import { createRuntime, schemaProblems } from "./runtime.js";

async function readPassword(): Promise<string> {
  if (process.env.AUTH_NEW_PASSWORD) return process.env.AUTH_NEW_PASSWORD;
  const rl = createInterface({ input: process.stdin });
  const line = (await rl.question("")).trim();
  rl.close();
  return line;
}

async function setPassword(email: string): Promise<void> {
  const rt = createRuntime();
  const ctx = await rt.auth.$context;
  const user = await ctx.internalAdapter.findUserByEmail(email.toLowerCase());
  if (!user) throw new Error(`No user with email ${email}`);
  const password = await readPassword();
  const { minPasswordLength, maxPasswordLength } = ctx.password.config;
  if (password.length < minPasswordLength || password.length > maxPasswordLength) {
    throw new Error(`The password must be ${minPasswordLength}-${maxPasswordLength} characters`);
  }
  const hash = await ctx.password.hash(password);
  const accounts = await ctx.internalAdapter.findAccounts(user.user.id);
  if (accounts.some((a) => a.providerId === "credential")) {
    await ctx.internalAdapter.updatePassword(user.user.id, hash);
  } else {
    await ctx.internalAdapter.linkAccount({ userId: user.user.id, providerId: "credential", accountId: user.user.id, password: hash });
  }
  await ctx.internalAdapter.updateUser(user.user.id, { emailVerified: true });
  console.log(`Password set for ${email} (email marked verified)`);
  await rt.pool.end();
}

async function checkSchema(): Promise<void> {
  const rt = createRuntime();
  const problems = await schemaProblems(rt);
  await rt.pool.end();
  if (problems.length) {
    console.error(problems.join("\n"));
    process.exit(1);
  }
  console.log("Better Auth schema: ok (nothing to create or add)");
}

const [cmd, arg] = process.argv.slice(2);
const run = cmd === "check-schema" ? checkSchema() : cmd === "set-password" && arg ? setPassword(arg) : null;
if (!run) {
  console.error("usage: cli.js check-schema | set-password <email>");
  process.exit(2);
}
run.catch((err) => {
  console.error((err as Error).message);
  process.exit(1);
});
