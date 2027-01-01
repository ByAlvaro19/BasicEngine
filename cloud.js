// Cloud variables through TurboWarp's server, only while the project is unchanged.
// A project loaded from a file has no ID, so TurboWarp itself never connects.
(() => {
  const SERVER = "wss://clouddata.turbowarp.org";
  // Everyone visiting this copy of the site shares one room. Change it to move to another.
  const ROOM = `basic-engine/${location.host}${location.pathname.replace(/index\.html$/, "")}`;
  let socket = null;
  let edited = false;
  let failures = 0;
  let retryAt = 0;

  const send = (method, data) => {
    const vm = window.vm;
    if (socket?.readyState !== WebSocket.OPEN) return;
    socket.send(JSON.stringify({method, user: vm.runtime.ioDevices.userData._username, project_id: ROOM, ...data}) + "\n");
  };

  const disconnect = () => {
    if (!socket) return;
    socket.onclose = null;
    socket.close();
    socket = null;
    window.vm.setCloudProvider(null);
  };

  const connect = vm => {
    socket = new WebSocket(SERVER);
    socket.onopen = () => {
      failures = 0;
      send("handshake");
      vm.setCloudProvider({
        createVariable: (name, value) => send("create", {name, value}),
        updateVariable: (name, value) => send("set", {name, value}),
        renameVariable: (name, newName) => send("rename", {name, new_name: newName}),
        deleteVariable: name => send("delete", {name}),
        requestCloseConnection: disconnect
      });
    };
    socket.onmessage = event => {
      for (const line of String(event.data).split("\n").filter(Boolean)) {
        const message = JSON.parse(line);
        if (message.method === "set") vm.postIOData("cloud", {varUpdate: {name: message.name, value: message.value}});
      }
    };
    socket.onclose = event => {
      console.warn("Cloud connection closed", event.code, event.reason);
      socket = null;
      vm.setCloudProvider(null);
      retryAt = Date.now() + 5000 * ++failures;
    };
  };

  setInterval(() => {
    const vm = window.vm;
    if (!vm?.runtime.targets.length || window.assetState.pending) return;
    // Opening the editor means the project may change, so it stays offline until a reload.
    if (!document.documentElement.classList.contains("view-project")) edited = true;
    if (edited) return disconnect();
    if (!socket && failures < 5 && Date.now() >= retryAt && vm.runtime.hasCloudData()) connect(vm);
  }, 500);
})();
