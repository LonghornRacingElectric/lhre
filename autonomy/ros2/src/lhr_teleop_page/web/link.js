// The two WebRTC connections: the commands, and the picture.

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

// The whole offer in one request. Without a STUN server, the browser finds its addresses at once.
async function offer(peer) {
  await peer.setLocalDescription(await peer.createOffer());
  const complete = new Promise(resolve => {
    peer.onicegatheringstatechange = () => peer.iceGatheringState === 'complete' && resolve();
  });
  if (peer.iceGatheringState !== 'complete') await Promise.race([complete, sleep(1000)]);
  return peer.localDescription;
}

async function post(url, type, body) {
  const response = await fetch(url, {method: 'POST', headers: {'Content-Type': type}, body});
  if (!response.ok) throw Object.assign(new Error(await response.text()), {status: response.status});
  return response;
}

// Keep a connection. make(peer) builds it, and good() says whether it still works. A connection
// that is not good for patience ms starts again.
async function keep(make, good, patience, failed) {
  for (;;) {
    const peer = new RTCPeerConnection();
    try {
      await make(peer);
      failed(null);
      let since = performance.now();
      while (performance.now() - since < patience && !['failed', 'closed'].includes(peer.connectionState)) {
        await sleep(200);
        if (good()) since = performance.now();
      }
    } catch (error) {
      failed(error);
    }
    peer.close();
    await sleep(1000);
  }
}

// The channel for the commands and the state. A lost message is not sent again, and a newer one
// never waits for it.
export function keepSession({onChannel, onState, good, failed}) {
  const page = crypto.randomUUID();
  return keep(async peer => {
    const channel = peer.createDataChannel('teleop', {ordered: false, maxRetransmits: 0});
    channel.onopen = () => onChannel(channel);
    channel.onmessage = event => onState(JSON.parse(event.data));
    const {sdp, type} = await offer(peer);
    const answer = await post('session', 'application/json', JSON.stringify({sdp, type, page}));
    await peer.setRemoteDescription(await answer.json());
  }, good, 3000, failed);
}

// The picture, with WHEP. The server can be teleop_page or MediaMTX.
export function keepVideo(url, {onTrack, good}) {
  return keep(async peer => {
    const {receiver} = peer.addTransceiver('video', {direction: 'recvonly'});
    // The operator needs the newest picture more than a smooth one.
    receiver.jitterBufferTarget = 0;
    peer.ontrack = event => onTrack(event.track);
    const answer = await post(url, 'application/sdp', (await offer(peer)).sdp);
    await peer.setRemoteDescription({type: 'answer', sdp: await answer.text()});
  }, good, 5000, error => error && console.warn('No picture:', error.message));
}
