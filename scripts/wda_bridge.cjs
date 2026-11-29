const net = require("node:net");

const [modulePath, device] = process.argv.slice(2);
const { utilities } = require(modulePath);

const server = net.createServer(async (client) => {
  client.on("error", () => client.destroy());
  try {
    const phone = await utilities.connectPort(device, 8100);
    if (client.destroyed) {
      phone.destroy();
      return;
    }
    phone.on("error", () => client.destroy());
    phone.on("end", () => client.end());
    client.on("close", () => phone.destroy());
    client.pipe(phone);
    phone.pipe(client);
  } catch {
    client.destroy();
  }
});

server.listen(0, "127.0.0.1", () => {
  process.stdout.write(String(server.address().port) + "\n");
});
