function handler(event) {
  var request = event.request;
  var path = request.uri;
  var accept = request.headers.accept;
  if (
    (request.method === "GET" || request.method === "HEAD") &&
    path !== "/api" &&
    path.indexOf("/api/") !== 0 &&
    path.indexOf(".") === -1 &&
    accept &&
    accept.value.indexOf("text/html") !== -1
  ) {
    request.uri = "/index.html";
  }
  return request;
}
