import type { CapacitorConfig } from "@capacitor/cli";

const config: CapacitorConfig = {
    appId: "com.wought.plus",
    appName: "Wought+",
    webDir: "dist",
    backgroundColor: "#0a0a0a",
    server: {
        // Use HTTPS scheme so WebView security and cookies match web behavior.
        // Never enable unrestricted cleartext traffic in production.
        androidScheme: "https",
        cleartext: false,
    },
    android: {
        backgroundColor: "#0a0a0a",
        allowMixedContent: false,
    },
    plugins: {
        StatusBar: {
            style: "DARK",
            backgroundColor: "#0a0a0a",
        },
    },
};

export default config;
