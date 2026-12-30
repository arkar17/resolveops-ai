"use client";

export function ErrorMessage() {
  return (
    <div role="alert">
      <h1>This page could not be loaded</h1>
      <p>The API may be starting or unavailable. Your data has not been changed.</p>
      <button type="button" className="button" onClick={() => window.location.reload()}>
        Try again
      </button>
    </div>
  );
}
