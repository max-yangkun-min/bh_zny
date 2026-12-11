import { installEmbedParentToken } from "./lib/embed-parent-token";
import { AuthProvider } from "./AuthContext";
import { InstallProvider } from "./InstallContext";
import { RuntimeProvider } from "./RuntimeContext";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { ThemeProvider } from "./ThemeContext";
import ErrorBoundary from "./components/ErrorBoundary";
import App from "./App";
import { ConfigProvider } from "./config/ConfigContext";
import "./index.css";

installEmbedParentToken();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ErrorBoundary>
      <RuntimeProvider>
        <AuthProvider>
          <ConfigProvider>
            <ThemeProvider>
              <InstallProvider>
                <BrowserRouter>
                  <App />
                </BrowserRouter>
              </InstallProvider>
            </ThemeProvider>
          </ConfigProvider>
        </AuthProvider>
      </RuntimeProvider>
    </ErrorBoundary>
  </StrictMode>
);
