import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../auth";
import type { AccountType } from "../types";

export default function AuthPage({ mode }: { mode: "login" | "signup" }) {
  const { signIn } = useAuth();
  const signup = mode === "signup";
  const [type, setType] = useState<AccountType>("person");
  const [name, setName] = useState("");
  const [org, setOrg] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = signup
        ? await api.signup({ name, email, password, account_type: type, org_name: type === "organisation" ? org : null })
        : await api.login(email, password);
      signIn(res.token, res.user);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="auth">
      <section className="auth-pitch">
        <span className="wordmark">Meeting Representative</span>
        <h1>Send an agent to the meetings you can't attend.</h1>
        <p>
          Give it a role and your instructions. It joins Google Meet at the time you set, interviews or listens, and hands
          you the transcript, notes and feedback afterwards.
        </p>
      </section>

      <form className="auth-form" onSubmit={submit}>
        <h2>{signup ? "Create your account" : "Log in"}</h2>

        {signup && (
          <fieldset className="seg" aria-label="Account type">
            <label className={type === "person" ? "on" : ""}>
              <input type="radio" name="type" checked={type === "person"} onChange={() => setType("person")} />
              Individual
            </label>
            <label className={type === "organisation" ? "on" : ""}>
              <input type="radio" name="type" checked={type === "organisation"} onChange={() => setType("organisation")} />
              Organisation
            </label>
          </fieldset>
        )}

        {signup && (
          <label className="field">
            <span>Your name</span>
            <input required value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" />
          </label>
        )}
        {signup && type === "organisation" && (
          <label className="field">
            <span>Organisation name</span>
            <input required value={org} onChange={(e) => setOrg(e.target.value)} autoComplete="organization" />
          </label>
        )}
        <label className="field">
          <span>Email</span>
          <input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" />
        </label>
        <label className="field">
          <span>Password</span>
          <input
            type="password" required minLength={signup ? 8 : 1} value={password}
            onChange={(e) => setPassword(e.target.value)} autoComplete={signup ? "new-password" : "current-password"}
          />
          {signup && <small>At least 8 characters.</small>}
        </label>

        {error && <p className="form-error" role="alert">{error}</p>}
        <button className="primary" disabled={busy}>{busy ? "One moment…" : signup ? "Create account" : "Log in"}</button>

        <p className="alt">
          {signup ? <>Already have an account? <Link to="/login">Log in</Link></> : <>New here? <Link to="/signup">Create an account</Link></>}
        </p>
      </form>
    </div>
  );
}
