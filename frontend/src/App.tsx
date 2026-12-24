import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { NavLink, Route, Routes } from "react-router-dom";
import { api, ApiError } from "./api";
import { CrossCheckPage } from "./pages/CrossCheck";
import { DocumentPage } from "./pages/Document";
import { Inbox } from "./pages/Inbox";
import { Review } from "./pages/Review";
import { SearchPage } from "./pages/Search";
import { Intake } from "./intake";
import { Notice } from "./ui";

export function App() {
  const session = useQuery({ queryKey: ["session"], queryFn: api.session });
  const stats = useQuery({ queryKey: ["stats"], queryFn: api.stats, enabled: session.isSuccess, refetchInterval: 4000 });
  const client = useQueryClient();
  if (session.isPending) return <p className="empty">Opening…</p>;
  if (session.error instanceof ApiError && session.error.status === 401) return <SignIn />;
  if (session.error) return <main><Notice tone="error">{session.error.message}</Notice></main>;
  return (
    <Intake>
      <header className="top">
        <NavLink to="/" className="brand"><img src="/icon.svg" alt="" width="22" height="22" />Document desk</NavLink>
        <nav aria-label="Main">
          <NavLink to="/" end>Inbox</NavLink>
          <NavLink to="/review">Review{stats.data?.needs_review ? <span className="count">{stats.data.needs_review.toLocaleString()}</span> : null}</NavLink>
          <NavLink to="/search">Search</NavLink>
          <NavLink to="/cross-check">Cross-check</NavLink>
        </nav>
        {session.data.sign_in_required && (
          <button className="quiet" onClick={() => api.signOut().then(() => client.invalidateQueries())}>Sign out {session.data.name}</button>
        )}
      </header>
      <Routes>
        <Route path="/" element={<Inbox />} />
        <Route path="/documents/:id" element={<DocumentPage />} />
        <Route path="/review" element={<Review />} />
        <Route path="/search" element={<SearchPage />} />
        <Route path="/cross-check" element={<CrossCheckPage />} />
        <Route path="*" element={<p className="empty">There is no page here. <NavLink to="/">Go to the inbox</NavLink></p>} />
      </Routes>
    </Intake>
  );
}

function SignIn() {
  const client = useQueryClient();
  const [key, setKey] = useState("");
  const [error, setError] = useState("");
  return (
    <form className="signin" onSubmit={(e) => {
      e.preventDefault();
      api.signIn(key).then(() => client.invalidateQueries(), (x: Error) => setError(x.message));
    }}>
      <h1>Document desk</h1>
      <label>Access key<input type="password" autoFocus autoComplete="current-password" value={key} onChange={(e) => setKey(e.target.value)} /></label>
      {error && <Notice tone="error">{error}</Notice>}
      <button className="primary" disabled={!key}>Sign in</button>
    </form>
  );
}
