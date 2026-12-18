/* Read-only RAM snapshot in ROM service mode. Appended to the pinned upstream
 * actions_dump.c prefix by ram_probe.sh. Sends the ROM identity query and
 * READRAM requests only. No RAM write, code upload, switch, exec or flash
 * command is issued. */
int main(int argc, char **argv) {
	static const struct { uint32_t addr, size; const char *name; } part[] = {
		{ 0x200000, 0x8000, "data.bin" },   /* BREC and driver state */
		{ 0x100000, 0x30000, "ram.bin" },   /* ROM state, BREC buffers, BREC code */
	};
	libusb_device_handle *device;
	usbio_t *io;
	usbc_cmd_t usbc;
	int len = 0x12;
	unsigned i;

	if (argc != 2 || chdir(argv[1])) ERR_EXIT("usage: ram_probe <new empty directory>\n");
	if (libusb_init(NULL) < 0) ERR_EXIT("libusb_init failed\n");
	device = libusb_open_device_with_vid_pid(NULL, 0x10d6, 0x10d6);
	if (!device) ERR_EXIT("No player in ROM service mode\n");
	io = usbio_init(device, 0);

	scsi_tag = 0;
	WRITE32_LE(&usbc.sig, USBC_SIG);
	WRITE32_LE(&usbc.tag, scsi_tag);
	WRITE32_LE(&usbc.data_len, len);
	usbc.flags = 0x80;
	usbc.lun = 0;
	usbc.cdb_len = 16;
	memset(usbc.cdb, 0, 16);
	usbc.cdb[0] = 0xcc;
	usbc.cdb[7] = len;
	usb_send(io, &usbc, USBC_LEN);
	if (usb_recv(io, len) != len || memcmp(io->buf, "\0CADFUD", 7) ||
			io->buf[7] != 0x30 || io->buf[8] != 0x51 || check_usbs(io, NULL))
		ERR_EXIT("Not the expected ATJ2157 ROM\n");

	adfu_chip = 2157;
	for (i = 0; i < sizeof part / sizeof *part; i++) {
		FILE *f = fopen(part[i].name, "rb");
		if (f) ERR_EXIT("Output already exists\n");
		if (dump_mem(io, part[i].addr, part[i].size, part[i].name, 0x200) != part[i].size)
			ERR_EXIT("Short read\n");
	}
	usbio_free(io);
	libusb_exit(NULL);
	return 0;
}
