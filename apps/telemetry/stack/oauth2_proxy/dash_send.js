// nginx checks a person when a WebSocket opens, and then the socket can stay
// open for days. This closes a socket that can send to the car's dash when the
// person's sign-in ends (ADR-045).

const SIGN_IN_TIME_MS = 24 * 3600 * 1000;  // The same time as --cookie-expire.

function until_sign_in_ends(s) {
    let end = 0;
    s.on('upstream', (data, flags) => {
        if (!end) {
            // The first data is the request from nginx.conf.template, which sets
            // this header. With no time in it, nothing passes.
            const signed_in_at = data.toString().match(/\r\nX-Signed-In-At: (\d+)\r\n/);
            end = signed_in_at ? signed_in_at[1] * 1000 + SIGN_IN_TIME_MS : 0;
        }
        // An error makes nginx close the socket, and this data does not reach the broker.
        if (Date.now() >= end) throw new Error('the sign-in ended, or its time is missing');
        s.send(data, flags);
    });
}

export default { until_sign_in_ends };
