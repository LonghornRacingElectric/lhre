// Stands in for dashd inside BeamNG. The game calls lhrDashFrame(frame) about 30 times a second, and the
// dash app gets each frame as a dashd message on its websocket, with null for each key the game has no value for.
(function () {
  "use strict";
  var config = window.LHR_DASH;
  var RealWebSocket = window.WebSocket;
  var open = [];
  var seq = 0;

  function ShimWebSocket(url, protocols) {
    if (url !== config.url) {
      return new RealWebSocket(url, protocols);
    }
    var self = this;
    self.url = url;
    self.protocol = "";
    self.readyState = 0;
    self.binaryType = "blob";
    self.bufferedAmount = 0;
    self.extensions = "";
    self.listeners = {open: [], message: [], close: [], error: []};
    // The app attaches its handlers after it makes the socket, so the socket opens on the next tick.
    setTimeout(function () {
      if (self.readyState !== 0) {
        return;
      }
      self.readyState = 1;
      open.push(self);
      self.emit("open", {type: "open"});
    }, 0);
  }

  ShimWebSocket.CONNECTING = 0;
  ShimWebSocket.OPEN = 1;
  ShimWebSocket.CLOSING = 2;
  ShimWebSocket.CLOSED = 3;
  ShimWebSocket.prototype.CONNECTING = 0;
  ShimWebSocket.prototype.OPEN = 1;
  ShimWebSocket.prototype.CLOSING = 2;
  ShimWebSocket.prototype.CLOSED = 3;
  ShimWebSocket.prototype.addEventListener = function (type, fn) {
    (this.listeners[type] = this.listeners[type] || []).push(fn);
  };
  ShimWebSocket.prototype.removeEventListener = function (type, fn) {
    var list = this.listeners[type] || [];
    var i = list.indexOf(fn);
    if (i >= 0) {
      list.splice(i, 1);
    }
  };
  ShimWebSocket.prototype.emit = function (type, event) {
    var handler = this["on" + type];
    if (typeof handler === "function") {
      handler.call(this, event);
    }
    (this.listeners[type] || []).slice().forEach(function (fn) {
      fn.call(this, event);
    }, this);
  };
  ShimWebSocket.prototype.send = function () {};
  ShimWebSocket.prototype.close = function (code) {
    if (this.readyState === 3) {
      return;
    }
    this.readyState = 3;
    var i = open.indexOf(this);
    if (i >= 0) {
      open.splice(i, 1);
    }
    this.emit("close", {type: "close", code: code || 1000, reason: "", wasClean: true});
  };
  window.WebSocket = ShimWebSocket;

  function block(keys, values) {
    var out = {};
    values = values || {};
    keys.forEach(function (key) {
      out[key] = values[key] === undefined ? null : values[key];
    });
    return out;
  }

  window.lhrDashFrame = function (frame) {
    seq += 1;
    var message = {seq: seq};
    Object.keys(config.keys).forEach(function (part) {
      message[part] = block(config.keys[part], frame[part]);
    });
    var data = JSON.stringify(message);
    open.slice().forEach(function (socket) {
      socket.emit("message", {type: "message", data: data});
    });
  };

  // The app saves its settings in localStorage. A page that may not use it gets an in-memory store instead.
  try {
    window.localStorage.setItem("lhr_dash_probe", "1");
    window.localStorage.removeItem("lhr_dash_probe");
  } catch (e) {
    var store = {};
    Object.defineProperty(window, "localStorage", {
      value: {
        getItem: function (k) { return Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null; },
        setItem: function (k, v) { store[k] = String(v); },
        removeItem: function (k) { delete store[k]; },
        clear: function () { store = {}; }
      }
    });
  }
})();
