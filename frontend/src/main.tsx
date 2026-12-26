import { Component, type ReactNode, StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { Provider } from "./store";
import "./styles.css";

/** Last line of defence: a rendering fault shows a recoverable message instead of a blank page. */
class Boundary extends Component<{ children: ReactNode }, { error: string | null }> {
  state = { error: null as string | null };
  static getDerivedStateFromError(e: Error) { return { error: e.message }; }
  render() {
    if (!this.state.error) return this.props.children;
    return <main className="entry"><div className="empty" role="alert"><strong>The screen could not be drawn</strong><p>{this.state.error}</p>
      <button className="btn btn-primary" onClick={() => location.reload()}>Reload</button></div></main>;
  }
}

createRoot(document.getElementById("root")!).render(<StrictMode><Boundary><Provider><App /></Provider></Boundary></StrictMode>);
