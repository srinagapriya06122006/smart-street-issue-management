class GoogleAuth {
    constructor() {
        this.clientId = "234810020059-ue4c7fhbu7uce1ibv81886r29i5q4sh1.apps.googleusercontent.com";
        this.apiBase = window.location.origin + "/api/";
        this.tokenClient = null;
        this.isRequestInProgress = false;
    }

    ensureGoogleScript() {
        return new Promise((resolve, reject) => {
            if (typeof google !== "undefined" && google.accounts && google.accounts.oauth2) {
                resolve();
                return;
            }
            const existing = document.querySelector('script[src*="accounts.google.com/gsi/client"]');
            if (existing) {
                existing.addEventListener("load", () => resolve());
                existing.addEventListener("error", () => reject(new Error("Failed to load Google Sign-In script")));
                // Poll briefly in case script already finished loading
                const start = Date.now();
                const timer = setInterval(() => {
                    if (typeof google !== "undefined" && google.accounts && google.accounts.oauth2) {
                        clearInterval(timer);
                        resolve();
                    } else if (Date.now() - start > 5000) {
                        clearInterval(timer);
                        reject(new Error("Google Sign-In script timed out. Check your internet connection or ad blocker."));
                    }
                }, 150);
                return;
            }
            const script = document.createElement("script");
            script.src = "https://accounts.google.com/gsi/client";
            script.async = true;
            script.defer = true;
            script.onload = () => resolve();
            script.onerror = () => reject(new Error("Failed to load Google Sign-In script"));
            document.head.appendChild(script);
        });
    }

    async login() {
        try {
            await this.ensureGoogleScript();
        } catch (err) {
            alert(err.message || "Google script not loaded. Please check your internet connection.");
            return;
        }

        if (this.isRequestInProgress) {
            return;
        }

        if (!google.accounts || !google.accounts.oauth2) {
            alert("Google OAuth client not available");
            return;
        }

        if (!this.tokenClient) {
            this.tokenClient = google.accounts.oauth2.initTokenClient({
                client_id: this.clientId,
                scope: "openid email profile",
                callback: this.handleTokenResponse.bind(this),
                error_callback: (err) => {
                    this.isRequestInProgress = false;
                    console.warn("Google OAuth popup error/closed:", err);
                }
            });
        }

        this.isRequestInProgress = true;
        this.tokenClient.requestAccessToken({ prompt: "consent" });
    }

    async handleTokenResponse(tokenResponse) {
        try {
            if (tokenResponse && tokenResponse.error) {
                throw new Error(tokenResponse.error_description || tokenResponse.error);
            }
            if (!tokenResponse || !tokenResponse.access_token) {
                throw new Error("No access token returned from Google");
            }

            console.log("Google Token:", tokenResponse.access_token);

            const profileRes = await fetch("https://www.googleapis.com/oauth2/v3/userinfo", {
                headers: {
                    "Authorization": "Bearer " + tokenResponse.access_token
                }
            });

            if (!profileRes.ok) {
                throw new Error("Unable to fetch Google user profile");
            }

            const payload = await profileRes.json();
            console.log("User Info:", payload);

            const res = await fetch(this.apiBase + "google-login/", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json"
                },
                body: JSON.stringify({
                    email: payload.email,
                    name: payload.name
                })
            });

            if (!res.ok) {
                const errorText = await res.text();
                console.error("Backend login error:", errorText);
                throw new Error("Backend login failed with status: " + res.status);
            }

            let data;
            try {
                data = await res.json();
            } catch (e) {
                console.error("Failed to parse backend response as JSON:", e);
                throw new Error("Invalid response from server");
            }

            if (!data.success) {
                alert("Backend login failed: " + (data.message || "Unknown error"));
                return;
            }

            const userData = {
                id: data.user_id || payload.sub || ("user_" + Date.now()),
                name: data.name || payload.name || "User",
                email: payload.email || "",
                role: data.role || "citizen",
                authorityLevel: data.authority_level || null,
                district: "central"
            };

            localStorage.setItem("user", JSON.stringify(userData));
            localStorage.setItem("currentUser", JSON.stringify(userData));
            localStorage.setItem("token", tokenResponse.access_token);
            if (typeof currentUser !== "undefined") {
                currentUser = userData;
            }

            if (typeof showNotification === "function") {
                showNotification("Login successful: " + userData.name, "success");
            }

            // Redirect based on role & authority level
            if (userData.role === "admin") {
                localStorage.setItem("civix_user", JSON.stringify(userData));
                localStorage.setItem("civix_page", "admin-dashboard");
                window.location.href = "/";
            } else if (userData.role === "authority" && userData.authorityLevel) {
                localStorage.setItem("currentEmail", userData.email);
                localStorage.setItem("civix_user", JSON.stringify(userData));
                localStorage.setItem("civix_page", userData.authorityLevel + "-dashboard");
                window.location.href = "/";
            } else if (typeof showPage === "function") {
                showPage("citizenDashboard");
            } else {
                window.location.href = "/index.html?page=citizenDashboard";
            }

        } catch (error) {
            console.error("Google login error:", error);
            alert("Google login failed: " + (error && error.message ? error.message : "Unknown error"));
        } finally {
            this.isRequestInProgress = false;
        }
    }
}

window.googleAuth = new GoogleAuth();
