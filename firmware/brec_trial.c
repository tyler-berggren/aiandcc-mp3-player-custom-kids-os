/* Read-only trial of the service-mode BREC job. Appended to the pinned
 * upstream actions_dump.c prefix by ram_probe.sh. The artifacts come from
 * `brec_job.py --build`. This host sends RAM writes, reads and exec requests
 * only. The job it starts has program and erase replaced by counters.
 *
 * usage: brec_trial <artifact dir> <new output dir> [pages]
 * pages > 0 also reads that many 16 KiB pages of each image copy.
 * The word `state` instead captures post-init RAM and a spare-byte scan. */
#define READER 0x11a400
#define REGS 0x11aa00
#define REGS_OUT 0x11ac00
#define CORE 0x10e900
#define JOB 0x11b000
#define RES 0x11b400
#define BUF 0x11c000

static uint8_t *load(const char *dir, const char *name, size_t *size) {
	char path[1024]; FILE *f; uint8_t *data; long n;
	snprintf(path, sizeof path, "%s/%s", dir, name);
	f = fopen(path, "rb");
	if (!f || fseek(f, 0, SEEK_END) || (n = ftell(f)) <= 0) ERR_EXIT("Missing %s\n", name);
	rewind(f);
	data = malloc(n);
	if (!data || fread(data, 1, n, f) != (size_t)n) ERR_EXIT("Unreadable %s\n", name);
	fclose(f);
	*size = n;
	return data;
}

static void save(const char *name, const void *data, size_t size) {
	FILE *f = fopen(name, "wbx");
	if (!f || fwrite(data, 1, size, f) != size || fclose(f)) ERR_EXIT("Cannot save %s\n", name);
}

static void put(usbio_t *io, uint32_t addr, const uint8_t *data, size_t size) {
	uint8_t *back = malloc(size);
	write_mem_buf(io, addr, size, data, 0x200);
	read_mem_buf(io, addr, size, back, 0x200);
	if (memcmp(back, data, size)) ERR_EXIT("Readback mismatch at 0x%x\n", addr);
	free(back);
}

static void run(usbio_t *io, uint32_t addr) {
	actions_cmd(io, CMD_ADFU_EXEC, 0, addr, 0, 0);
	if (check_usbs(io, NULL)) ERR_EXIT("No reply after exec at 0x%x\n", addr);
}

static void regs(usbio_t *io, const char *name) {
	uint32_t r[32]; unsigned i;
	run(io, REGS);
	read_mem_buf(io, REGS_OUT, sizeof r, r, 0x200);
	if (r[2] != 0x53474552) ERR_EXIT("Register probe failed\n");
	save(name, r, sizeof r);
	for (i = 3; i < 24; i++) fprintf(stderr, "%s[%u] = %08x\n", name, i, r[i]);
}

int main(int argc, char **argv) {
	libusb_device_handle *device;
	usbio_t *io;
	usbc_cmd_t usbc;
	size_t reader_n, regs_n, core_n, job_n;
	uint8_t *reader, *regs_code, *core, *job, *page = malloc(0x4000);
	uint32_t res[0x140], pages = argc == 4 ? strtoul(argv[3], NULL, 0) : 0;
	/* out[9] in a command reply is the stock log counter at RES + 0x34. */
	int len = 0x12;

	int rewrite = argc >= 6 && argc % 2 == 0 && !strcmp(argv[3], "rewrite"), pair;
	if (argc < 3 || (argc > 4 && !rewrite))
		ERR_EXIT("usage: brec_trial <artifacts> <new output dir> [pages | state | full | ... | rewrite <block> <file> ...]\n");
	{
		char marker[1024]; FILE *f;
		snprintf(marker, sizeof marker, "%s/WRITES", argv[1]);
		f = fopen(marker, "rb");
		if (!!f != rewrite) ERR_EXIT("Artifact build does not match the requested mode\n");
		if (f) fclose(f);
	}
	reader = load(argv[1], "reader.bin", &reader_n);
	regs_code = load(argv[1], "regs.bin", &regs_n);
	core = load(argv[1], "core.bin", &core_n);
	job = load(argv[1], "job.bin", &job_n);
	if (core_n != 47104 || reader_n > 0x400 || regs_n > 0x200 || job_n > 0x400)
		ERR_EXIT("Unexpected artifact size\n");
	if (mkdir(argv[2], 0700) || chdir(argv[2])) ERR_EXIT("Output directory must be new\n");

	if (libusb_init(NULL) < 0) ERR_EXIT("libusb_init failed\n");
	device = libusb_open_device_with_vid_pid(NULL, 0x10d6, 0x10d6);
	if (!device) ERR_EXIT("No player in ROM service mode\n");
	io = usbio_init(device, 0);

	scsi_tag = 0;
	WRITE32_LE(&usbc.sig, USBC_SIG);
	WRITE32_LE(&usbc.tag, scsi_tag);
	WRITE32_LE(&usbc.data_len, len);
	usbc.flags = 0x80; usbc.lun = 0; usbc.cdb_len = 16;
	memset(usbc.cdb, 0, 16);
	usbc.cdb[0] = 0xcc; usbc.cdb[7] = len;
	usb_send(io, &usbc, USBC_LEN);
	if (usb_recv(io, len) != len || memcmp(io->buf, "\0CADFUD", 7) ||
			io->buf[7] != 0x30 || io->buf[8] != 0x51 || check_usbs(io, NULL))
		ERR_EXIT("Not the expected ATJ2157 ROM\n");
	adfu_chip = 2157;

	/* The stock BREC must still be in RAM, apart from the six bytes main sets. */
	{
		uint8_t *now = malloc(core_n); size_t i, bad = 0;
		read_mem_buf(io, CORE, core_n, now, 0x200);
		save("brec-before.bin", now, core_n);
		for (i = 0; i < core_n; i++)
			if (now[i] != core[i] && !(i >= 0x994 && i < 0x9a0) &&
					!(i >= 0x500 && i < 0x504) && !(i >= 0x52a && i < 0x52e) &&
					!(i >= 0x5d98 && i < 0x5d9c) && !(i >= 0x6344 && i < 0x6348) &&
					!(i >= 0x9494 && i < 0x9498) && !(i >= 0x6916 && i < 0x691a) && !(i >= 0xab96 && i < 0xab98)) bad++;
		if (bad) ERR_EXIT("RAM does not hold the expected BREC (%u bytes differ)\n", (unsigned)bad);
		free(now);
	}

	put(io, READER, reader, reader_n);
	adfu_switch(io, READER);
	io->timeout = 30000;
	fprintf(stderr, "reader running\n");

	put(io, REGS, regs_code, regs_n);
	regs(io, "regs-before.bin");

	put(io, CORE, core, core_n);
	put(io, JOB, job, job_n);
	memset(res, 0, sizeof res);
	res[0] = RES + 0x10; res[1] = 0x3f0; res[4] = 0x424f4a52;
	put(io, RES, (uint8_t *)res, sizeof res);
	fprintf(stderr, "job loaded, starting stock init\n");

	run(io, JOB);
	read_mem_buf(io, RES, sizeof res, res, 0x200);
	save("result.bin", res, sizeof res);
	fprintf(stderr, "stage %x rc %x programs %u erases %u\n", res[5], res[6], res[7], res[8]);
	regs(io, "regs-after.bin");
	if (res[5] != 2 || res[6] || res[7] || res[8]) ERR_EXIT("Job did not finish cleanly\n");
	read_mem_buf(io, BUF, 0x4000, page, 0x200);
	save("header.bin", page, 0x4000);

	if (argc == 4 && (!strcmp(argv[3], "state") || !strcmp(argv[3], "full"))) {
		/* Post-init state for offline emulation of the write path. Reads only. */
		static const uint32_t window[] = { 0x200000, 0x204000, 0x300000, 0x304000 };
		uint8_t *ram = malloc(0x30000), *scan = malloc(4096 * 16);
		unsigned i;
		FILE *f = fopen("windows.bin", "wbx");
		if (!f) ERR_EXIT("Cannot create windows.bin\n");
		for (i = 0; i < 4; i++) {
			uint32_t args[2] = { window[i], 0x4000 }, cmd = 3;
			write_mem_buf(io, RES + 0x24, 8, args, 0x200);
			write_mem_buf(io, RES + 0xc, 4, &cmd, 0x200);
			run(io, JOB);
			read_mem_buf(io, BUF, 0x4000, page, 0x1000);
			if (fwrite(page, 1, 0x4000, f) != 0x4000) ERR_EXIT("Write failed\n");
		}
		if (fclose(f)) ERR_EXIT("Write failed\n");
		read_mem_buf(io, 0x100000, 0x30000, ram, 0x1000);
		save("ram-after-init.bin", ram, 0x30000);
		f = fopen("first-sectors.bin", "wbx");
		if (!f) ERR_EXIT("Cannot create first-sectors.bin\n");
		for (i = 0; i < 4096; i++) {
			/* Four sectors and all eight spare bytes of pages 0 and 1 of every block. */
			uint32_t args[2] = { i / 2 | (i & 1) << 16, 4 }, cmd = 4, out[10];
			write_mem_buf(io, RES + 0x24, 8, args, 0x200);
			if (!i) write_mem_buf(io, RES + 0xc, 4, &cmd, 0x200);
			run(io, JOB);
			read_mem_buf(io, RES + 0x10, sizeof out, out, 0x200);
			if (out[1] != 2) ERR_EXIT("Raw read failed at %u\n", i);
			memcpy(scan + i * 16, &out[2], 4);
			read_mem_buf(io, RES + 0x4c0, 8, scan + i * 16 + 4, 0x200);
			memcpy(scan + i * 16 + 12, &args[0], 4);
			read_mem_buf(io, BUF, 0x800, page, 0x800);
			if (fwrite(page, 1, 0x800, f) != 0x800) ERR_EXIT("Write failed\n");
			if (i % 512 == 0) fprintf(stderr, "scan %u\n", i);
		}
		if (fclose(f)) ERR_EXIT("Write failed\n");
		save("scan.bin", scan, 4096 * 16);
		read_mem_buf(io, RES, sizeof res, res, 0x200);
		save("result-end.bin", res, sizeof res);
		regs(io, "regs-end.bin");
		pages = 0;
		{ uint32_t cmd = 4; write_mem_buf(io, RES + 0xc, 4, &cmd, 0x200); }
	}
	if (argc == 4 && !strcmp(argv[3], "chipheads")) {
		/* Four sectors and spare bytes of pages 0 and 1 of every block on chips 1-3. */
		unsigned chip, i;
		for (chip = 1; chip < 4; chip++) {
			char name[32];
			uint8_t *scan = malloc(4096 * 16);
			FILE *f;
			snprintf(name, sizeof name, "heads-%u.bin", chip);
			f = fopen(name, "wbx");
			if (!f) ERR_EXIT("Cannot create output\n");
			for (i = 0; i < 4096; i++) {
				uint32_t args[2] = { i / 2 | (i & 1) << 16, 4 | chip << 8 }, cmd = 4, out[4];
				write_mem_buf(io, RES + 0x24, 8, args, 0x200);
				if (!i) write_mem_buf(io, RES + 0xc, 4, &cmd, 0x200);
				run(io, JOB);
				read_mem_buf(io, RES + 0x10, sizeof out, out, 0x200);
				if (out[1] != 2) ERR_EXIT("Raw read failed at %u\n", i);
				memcpy(scan + i * 16, &out[2], 4);
				read_mem_buf(io, RES + 0x4c0, 8, scan + i * 16 + 4, 0x200);
				memcpy(scan + i * 16 + 12, &args[0], 4);
				read_mem_buf(io, BUF, 0x800, page, 0x800);
				if (fwrite(page, 1, 0x800, f) != 0x800) ERR_EXIT("Write failed\n");
				if (i % 1024 == 0) fprintf(stderr, "scan chip %u %u\n", chip, i);
			}
			if (fclose(f)) ERR_EXIT("Write failed\n");
			snprintf(name, sizeof name, "scan-%u.bin", chip);
			save(name, scan, 4096 * 16);
			free(scan);
		}
		pages = 0;
	}
	if (argc == 4 && !strcmp(argv[3], "bisect")) {
		/* For every written block on chip 0, the pages stock's own last-page
		 * search would probe, plus the neighbours of the result. Raw reads only. */
		FILE *f = fopen("probes.bin", "wbx"), *g = fopen("probes-tags.bin", "wbx");
		unsigned block, total = 0;
		if (!f || !g) ERR_EXIT("Cannot create output\n");
		for (block = 0; block < 2048; block++) {
			int p = 255, step = 128, k, last = -1;
			uint32_t cmd = 4, out[4];
			for (k = 0; k < 12; k++) {
				uint32_t args[2]; uint8_t tag[16]; int pg, written;
				if (k < 9) pg = p;
				else if (k == 9) pg = last > 0 ? last - 1 : 0;
				else if (k == 10) pg = last >= 0 && last < 511 ? last + 1 : 511;
				else pg = 0;
				args[0] = block | (uint32_t)pg << 16; args[1] = 4;
				write_mem_buf(io, RES + 0x24, 8, args, 0x200);
				if (!total) write_mem_buf(io, RES + 0xc, 4, &cmd, 0x200);
				run(io, JOB);
				read_mem_buf(io, RES + 0x10, sizeof out, out, 0x200);
				if (out[1] != 2) ERR_EXIT("Raw read failed at %u/%d\n", block, pg);
				memcpy(tag, &out[2], 4);
				read_mem_buf(io, RES + 0x4c0, 8, tag + 4, 0x200);
				memcpy(tag + 12, &args[0], 4);
				read_mem_buf(io, BUF, 0x800, page, 0x800);
				if (fwrite(page, 1, 0x800, f) != 0x800 || fwrite(tag, 1, 16, g) != 16)
					ERR_EXIT("Write failed\n");
				total++;
				written = out[2] != 0xff;
				if (k < 9) {
					if (written && pg > last) last = pg;
					p += written ? step : -step;
					step /= 2;
				}
			}
			if (block % 256 == 0) fprintf(stderr, "bisect block %u\n", block);
		}
		if (fclose(f) || fclose(g)) ERR_EXIT("Write failed\n");
		pages = 0;
	}
	if (argc == 4 && !strcmp(argv[3], "meta")) {
		/* Metadata blocks 5-15 in full, then pages 0 and 1 of every block with
		 * all eight spare bytes. Raw stock page reads only. */
		unsigned pass, i, total[2] = { 11 * 512, 4096 };
		for (pass = 0; pass < 2; pass++) {
			FILE *f = fopen(pass ? "heads.bin" : "meta.bin", "wbx");
			uint8_t *tags = malloc(total[pass] * 16);
			unsigned size = pass ? 0x800 : 0x4000;
			if (!f) ERR_EXIT("Cannot create output\n");
			for (i = 0; i < total[pass]; i++) {
				uint32_t block = pass ? i / 2 : 5 + i / 512, pg = pass ? i & 1 : i % 512;
				uint32_t args[2] = { block | pg << 16, size >> 9 }, cmd = 4, out[4];
				write_mem_buf(io, RES + 0x24, 8, args, 0x200);
				if (!i && !pass) write_mem_buf(io, RES + 0xc, 4, &cmd, 0x200);
				run(io, JOB);
				read_mem_buf(io, RES + 0x10, sizeof out, out, 0x200);
				if (out[1] != 2) ERR_EXIT("Raw read failed at %u\n", i);
				memcpy(tags + i * 16, &out[2], 4);
				read_mem_buf(io, RES + 0x4c0, 8, tags + i * 16 + 4, 0x200);
				memcpy(tags + i * 16 + 12, &args[0], 4);
				read_mem_buf(io, BUF, size, page, 0x1000);
				if (fwrite(page, 1, size, f) != size) ERR_EXIT("Write failed\n");
				if (i % 512 == 0) fprintf(stderr, "pass %u item %u\n", pass, i);
			}
			if (fclose(f)) ERR_EXIT("Write failed\n");
			save(pass ? "heads-tags.bin" : "meta-tags.bin", tags, total[pass] * 16);
			free(tags);
		}
		read_mem_buf(io, RES, sizeof res, res, 0x200);
		save("result-end.bin", res, sizeof res);
		regs(io, "regs-end.bin");
		pages = 0;
	}
	if (argc == 4 && !strcmp(argv[3], "full")) {
		/* One consistent set: metadata blocks 5-15 plus every block in stock's
		 * own mapping list, taken from the post-init snapshot. */
		static char list[1024];
		char *end = list + sprintf(list, "blocks:5,6,7,8,9,10,11,12,13,14,15");
		unsigned i;
		for (i = 0; i < 16; i++) {
			uint16_t *entry = (uint16_t *)((uint8_t *)res + 0x380 + i * 8);
			if (entry[1] == 0xffff) break;
			end += sprintf(end, ",%u", entry[1]);
		}
		fprintf(stderr, "%s\n", list);
		argv[3] = list;
	}
	if (argc == 4 && !strncmp(argv[3], "blocks:", 7)) {
		/* Every page of the listed blocks, with spare bytes. Raw stock page reads only. */
		FILE *f = fopen("blocks.bin", "wbx"), *g = fopen("blocks-tags.bin", "wbx");
		char *next = argv[3] + 7;
		unsigned i, first = 1;
		if (!f || !g) ERR_EXIT("Cannot create output\n");
		while (*next) {
			/* A token is block or chip.block. */
			uint32_t chip = 0, block = strtoul(next, &next, 0);
			if (*next == '.') { chip = block; block = strtoul(next + 1, &next, 0); }
			if (*next == ',') next++;
			if (block >= 2048 || chip > 3) ERR_EXIT("Bad block number\n");
			for (i = 0; i < 512; i++) {
				uint32_t args[2] = { block | i << 16, 32 | chip << 8 }, cmd = 4, out[4];
				uint8_t tag[16];
				write_mem_buf(io, RES + 0x24, 8, args, 0x200);
				if (first) write_mem_buf(io, RES + 0xc, 4, &cmd, 0x200);
				first = 0;
				run(io, JOB);
				read_mem_buf(io, RES + 0x10, sizeof out, out, 0x200);
				if (out[1] != 2) ERR_EXIT("Raw read failed at %u/%u\n", block, i);
				memcpy(tag, &out[2], 4);
				read_mem_buf(io, RES + 0x4c0, 8, tag + 4, 0x200);
				args[0] |= chip << 12;   /* recorded position: block | chip << 12 | page << 16 */
				memcpy(tag + 12, &args[0], 4);
				read_mem_buf(io, BUF, 0x4000, page, 0x1000);
				if (fwrite(page, 1, 0x4000, f) != 0x4000 || fwrite(tag, 1, 16, g) != 16)
					ERR_EXIT("Write failed\n");
			}
			fprintf(stderr, "block %u\n", block);
		}
		if (fclose(f) || fclose(g)) ERR_EXIT("Write failed\n");
		regs(io, "regs-end.bin");
		pages = 0;
	}
	for (pair = 4; rewrite && pair < argc; pair += 2) {
		/* Write one primary image block the way the stock repair does, then verify
		 * it page by page. PROGRAMS AND ERASES NAND. The mirror must hold the stock
		 * block from the artifact folder before anything is written. */
		uint32_t block = strtoul(argv[pair], NULL, 0), count, i, cmd, out[10], before[14], after[14], word[4];
		size_t size, stock_size; uint8_t *want, *stock, *got = malloc(0x4000);
		char path[1024], name[32];
		if (argv[pair + 1][0] == '/') snprintf(path, sizeof path, "%s", argv[pair + 1]);
		else ERR_EXIT("Block file must be an absolute path\n");
		{ FILE *f = fopen(path, "rb"); long n;
		  if (!f || fseek(f, 0, SEEK_END) || (n = ftell(f)) <= 0) ERR_EXIT("Missing block file\n");
		  rewind(f); size = n; want = malloc(size);
		  if (fread(want, 1, size, f) != size) ERR_EXIT("Unreadable block file\n"); fclose(f); }
		count = size / 0x4000;
		if (block > 6 || size % 0x4000 || !count || count > 512) ERR_EXIT("Bad block or size\n");
		snprintf(name, sizeof name, "stock%u.bin", (unsigned)block);
		if (argv[1][0] != '/') ERR_EXIT("Artifact folder must be an absolute path\n");
		stock = load(argv[1], name, &stock_size);
		if (stock_size != size) ERR_EXIT("Block file and stock block differ in size\n");
#define COMMAND(c, a0, a1) do { uint32_t a_[2] = { a0, a1 }; cmd = c; \
		write_mem_buf(io, RES + 0x24, 8, a_, 0x200); write_mem_buf(io, RES + 0xc, 4, &cmd, 0x200); \
		run(io, JOB); read_mem_buf(io, RES + 0x10, sizeof out, out, 0x200); \
		if (out[1] != 2) ERR_EXIT("Command %u did not finish\n", (unsigned)c); } while (0)
#define TABLE(dst) do { COMMAND(3, 0x2037b4, 16); read_mem_buf(io, BUF, 16, word, 16); \
		COMMAND(3, word[2], 28); read_mem_buf(io, BUF, 28, dst, 28); } while (0)
		TABLE(before);
		fprintf(stderr, "block %u is physical %u\n", block, ((uint16_t *)before)[block]);
		for (i = 0; i < count; i++) {           /* the mirror must hold the stock block */
			uint32_t logged = out[9];
			COMMAND(1, 7 * 512 * 32 + (block * 512 + i) * 32, 32);
			read_mem_buf(io, BUF, 0x4000, got, 0x1000);
			if (out[2] || memcmp(got, stock + i * 0x4000, 0x4000) || (i && out[9] != logged))
				ERR_EXIT("Mirror page %u is not stock. Nothing written to this block.\n", i);
		}
		fprintf(stderr, "mirror holds stock block %u, writing %u pages (%s)\n", (unsigned)block, count,
			memcmp(want, stock, size) ? "changed content" : "stock content");
		for (i = 0; i < count; i++) {
			write_mem_buf(io, BUF, 0x4000, want + i * 0x4000, 0x1000);
			read_mem_buf(io, BUF, 0x4000, got, 0x1000);
			if (memcmp(got, want + i * 0x4000, 0x4000)) ERR_EXIT("Buffer mismatch before page %u\n", i);
			COMMAND(5, (block * 512 + i) * 32, 32);
			if (out[2]) ERR_EXIT("Stock write refused page %u (%x)\n", i, out[2]);
			if (i % 32 == 0) fprintf(stderr, "wrote page %u\n", i);
		}
		COMMAND(6, 0, 0);
		if (out[2]) ERR_EXIT("Flush failed\n");
		COMMAND(7, 0, 0);
		fprintf(stderr, "zone map commit %x\n", out[2]);
		TABLE(after);
		{ uint16_t moved = ((uint16_t *)after)[block];
		  uint32_t logged, bad = 0;
		  fprintf(stderr, "block %u is now physical %u\n", block, moved);
		  { char n1[40], n2[40]; snprintf(n1, sizeof n1, "table-before-%u.bin", (unsigned)block);
		    snprintf(n2, sizeof n2, "table-after-%u.bin", (unsigned)block); save(n1, before, 28); save(n2, after, 28); }
		  for (i = 0; i < 14; i++)
			if (i != block && ((uint16_t *)after)[i] != ((uint16_t *)before)[i]) ERR_EXIT("Another block moved\n");
		  for (i = 0; i < count; i++) {     /* raw pages: no fallback to the mirror is possible here */
			uint8_t tag[8];
			COMMAND(4, moved | i << 16, 32);
			read_mem_buf(io, RES + 0x4c0, 8, tag, 8);
			read_mem_buf(io, BUF, 0x4000, got, 0x1000);
			if (out[2] != 1 || memcmp(got, want + i * 0x4000, 0x4000) || tag[0] != 0xff || tag[1] != 0x40 ||
					tag[2] != block || tag[3] || (tag[4] | (tag[5] & 0xf) << 8) != i) {
				fprintf(stderr, "RAW MISMATCH page %u rc %x tag %02x%02x%02x%02x%02x%02x\n", i, out[2],
					tag[0], tag[1], tag[2], tag[3], tag[4], tag[5]);
				bad++;
			}
		  }
		  if (count < 512) { COMMAND(4, moved | count << 16, 32); fprintf(stderr, "page after the data reads %x\n", out[2]); }
		  COMMAND(1, block * 512 * 32, 32); logged = out[9];
		  for (i = 0; i < count; i++) {
			COMMAND(1, (block * 512 + i) * 32, 32);
			read_mem_buf(io, BUF, 0x4000, got, 0x1000);
			if (out[2] || out[9] != logged || memcmp(got, want + i * 0x4000, 0x4000)) { bad++; fprintf(stderr, "READ MISMATCH page %u\n", i); }
		  }
		  fprintf(stderr, bad ? "VERIFY FAILED: %u pages\n" : "block verified, %u bad pages\n", bad);
		  if (bad) ERR_EXIT("Write did not verify. Stop and decide before resetting.\n");
		}
		free(want); free(stock); free(got);
		pages = 0;
	}
	if (rewrite) {
		read_mem_buf(io, RES, sizeof res, res, 0x200);
		save("result-end.bin", res, sizeof res);
		regs(io, "regs-end.bin");
	}
	if (pages) {
		unsigned copy, i;
		for (copy = 0; copy < 2; copy++) {
			FILE *f = fopen(copy ? "mirror.bin" : "primary.bin", "wbx");
			if (!f) ERR_EXIT("Cannot create image file\n");
			for (i = 0; i < pages; i++) {
				uint32_t args[2] = { copy * 7 * 512 * 32 + i * 32, 32 }, cmd = 1, out[8];
				write_mem_buf(io, RES + 0x24, 8, args, 0x200);
				if (!i) write_mem_buf(io, RES + 0xc, 4, &cmd, 0x200);
				run(io, JOB);
				read_mem_buf(io, RES + 0x10, sizeof out, out, 0x200);
				if (out[1] != 2 || out[2] || out[3] || out[4])
					ERR_EXIT("Read failed at copy %u page %u\n", copy, i);
				read_mem_buf(io, BUF, 0x4000, page, 0x1000);
				if (fwrite(page, 1, 0x4000, f) != 0x4000) ERR_EXIT("Write failed\n");
				if (i % 256 == 0) fprintf(stderr, "copy %u page %u\n", copy, i);
			}
			if (fclose(f)) ERR_EXIT("Write failed\n");
		}
		regs(io, "regs-end.bin");
	}
	usbio_free(io);
	libusb_exit(NULL);
	fprintf(stderr, "done\n");
	return 0;
}
