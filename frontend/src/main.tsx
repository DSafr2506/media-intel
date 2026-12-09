import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./ui/App";
import { Product } from "./product/Product";
import "./ui/styles.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    {document.documentElement.dataset.mode === "team" ? <Product /> : <App />}
  </StrictMode>,
);
