import { AuthProvider } from "./AuthContext";
import { InstallProvider } from "./InstallContext";
import { RuntimeProvider } from "./RuntimeContext";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { ThemeProvider } from "./ThemeContext";
import ErrorBoundary from "./components/ErrorBoundary";
import App from "./App";
import { BrandingProvider } from "./branding/BrandingContext";
import "./index.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ErrorBoundary>
      <RuntimeProvider>
        <AuthProvider>
          <BrandingProvider>
            <ThemeProvider>
              <InstallProvider>
                <BrowserRouter>
                  <App />
                </BrowserRouter>
              </InstallProvider>
            </ThemeProvider>
          </BrandingProvider>
        </AuthProvider>
      </RuntimeProvider>
    </ErrorBoundary>
  </StrictMode>
);
