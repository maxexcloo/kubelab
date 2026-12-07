// Creates or updates Studio's read-only LibreChat user. Credentials come from the environment, so
// they never appear in arguments or files.
const admin = connect(
  `mongodb://root:${encodeURIComponent(process.env.MONGODB_ROOT_PASSWORD)}@mongodb:27017/admin`,
);
const user = {
  pwd: process.env.STUDIO_READER_PASSWORD,
  roles: [{ role: "read", db: "LibreChat" }],
};
if (admin.getUser("studio-reader")) admin.updateUser("studio-reader", user);
else admin.createUser({ user: "studio-reader", ...user });
print("studio-reader is up to date");
