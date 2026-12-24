import { Component, type ErrorInfo, type ReactNode } from "react";
import { Button } from "./Button";

interface Props {
  /** What was being drawn ("This Stage run", "Calendar"), for the message. */
  what: string;
  /** Show nothing instead of a message, for something the page is complete without. */
  quiet?: boolean;
  children: ReactNode;
}

/** Catches an error while drawing and shows it in place. Without one, a single record in an unexpected shape would blank the whole
 *  window until a reload. One around each page, the city and each Stage run, so a bad record costs only that. (React has no hook for this.) */
export class RenderBoundary extends Component<Props, { error: Error | null }> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error) { return { error }; }

  componentDidCatch(error: Error, info: ErrorInfo) { console.error(`Couldn't show ${this.props.what}`, error, info.componentStack); }

  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    if (this.props.quiet) return null;
    return (
      <div role="alert" className="state" data-tone="bad">
        <h2>{this.props.what} can't be shown.</h2>
        <p>Something in it is not in the shape this page expects: {error.message}</p>
        <Button onClick={() => this.setState({ error: null })}>Try again</Button>
      </div>
    );
  }
}
