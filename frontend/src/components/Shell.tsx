import { NavLink } from "react-router-dom";
import { useAuth } from "../auth";

export default function Shell({ children }: { children: React.ReactNode }) {
  const { user, signOut } = useAuth();
  return (
    <div className="shell">
      <nav className="rail" aria-label="Main">
        <span className="wordmark">Meeting Representative</span>
        <ul>
          <li><NavLink to="/" end>Agents</NavLink></li>
          <li><NavLink to="/meetings">All meetings</NavLink></li>
        </ul>
        <div className="who">
          <strong>{user?.name}</strong>
          <span>{user?.account_type === "organisation" ? user.org_name : user?.email}</span>
          <button className="link" onClick={signOut}>Sign out</button>
        </div>
      </nav>
      <main className="content">{children}</main>
    </div>
  );
}
