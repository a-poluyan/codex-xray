function FindProxyForURL(url, host) {
    host = host.toLowerCase().replace(/\.$/, "");
    var domains = ["chatgpt.com", "openai.com", "oaistatic.com", "oaiusercontent.com"];

    for (var i = 0; i < domains.length; i++) {
        var domain = domains[i];
        if (host === domain || host.slice(-(domain.length + 1)) === "." + domain) {
            return "PROXY 127.0.0.1:10809";
        }
    }

    return "DIRECT";
}
