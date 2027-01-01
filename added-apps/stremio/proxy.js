// Proxy for Stremio's own server and ffmpeg. The hosts ending in one of the
// given suffixes go through Cloudflare WARP, or directly if WARP does not
// answer; everything else goes directly.
//   node stremio-proxy.js <port> <WARP port> <suffix>...
const http = require("http");
const net = require("net");

const [port, warpPort, ...suffixes] = process.argv.slice(2);
const TIMEOUT = 8000;

function direct(host, targetPort, done) {
  const socket = net.connect({ host, port: targetPort });
  socket.once("connect", () => done(null, socket));
  socket.once("error", done);
}

function throughWarp(host, targetPort, done) {
  const request = http.request({
    host: "127.0.0.1",
    port: warpPort,
    method: "CONNECT",
    path: `${host}:${targetPort}`,
    timeout: TIMEOUT,
  });
  request.on("timeout", () => request.destroy(new Error("WARP did not answer")));
  request.once("error", done);
  request.once("connect", (response, socket, head) => {
    if (response.statusCode !== 200) {
      socket.destroy();
      return done(new Error(`WARP answered ${response.statusCode}`));
    }
    socket.setTimeout(0);
    if (head.length) socket.unshift(head);
    done(null, socket);
  });
  request.end();
}

function connect(host, targetPort, done) {
  if (!suffixes.some((suffix) => host.endsWith(suffix))) return direct(host, targetPort, done);
  throughWarp(host, targetPort, (error, socket) => {
    if (!error) return done(null, socket);
    console.error(`stremio-proxy: ${error.message}, connecting directly`);
    direct(host, targetPort, done);
  });
}

// Plain http:// links.
const server = http.createServer((request, response) => {
  let url;
  try {
    url = new URL(request.url);
  } catch {
    return response.writeHead(400).end();
  }
  const upstream = http.request(url, { method: request.method, headers: request.headers }, (answer) => {
    response.writeHead(answer.statusCode, answer.headers);
    answer.pipe(response);
  });
  upstream.on("error", () => (response.headersSent ? response.destroy() : response.writeHead(502).end()));
  response.on("close", () => upstream.destroy());
  request.pipe(upstream);
});

// https:// links.
server.on("connect", (request, client, head) => {
  client.on("error", () => client.destroy());
  const { hostname, port: targetPort } = new URL(`http://${request.url}`);
  connect(hostname.replace(/^\[|\]$/g, ""), Number(targetPort || 80), (error, upstream) => {
    if (error || client.destroyed) {
      upstream?.destroy();
      return client.end("HTTP/1.1 502 Bad Gateway\r\n\r\n");
    }
    upstream.on("error", () => client.destroy());
    client.on("close", () => upstream.destroy());
    upstream.on("close", () => client.destroy());
    client.write("HTTP/1.1 200 Connection established\r\n\r\n");
    if (head.length) upstream.write(head);
    upstream.pipe(client);
    client.pipe(upstream);
  });
});

server.listen(Number(port), "127.0.0.1");
