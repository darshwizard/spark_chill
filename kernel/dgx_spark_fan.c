// SPDX-License-Identifier: GPL-2.0-only
/* DGX Spark-only leased leased temperature-policy thermal-input fan controller. The ORIGINAL EC 3.13.7
 * routine 0xc3a14 accepts command 0x10, decikelvin at offset 4, and uses it for
 * the fan policy. Zero clears that input and enables physical sensors again.
 * The exact 8-byte transport is the stock SoC 2.158.15 routine 0x93977768 /
 * 0x93978030. No flash, arbitrary-address, PWM-register, or raw-packet API.
 * Real temperature and actual fan response are monitored by the companion service.
 * This remains a temperature-input method, not independent PWM ownership.
 */
#include <linux/arm_ffa.h>
#include <linux/capability.h>
#include <linux/delay.h>
#include <linux/device.h>
#include <linux/dmi.h>
#include <linux/errno.h>
#include <linux/jiffies.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/notifier.h>
#include <linux/reboot.h>
#include <linux/slab.h>
#include <linux/string.h>
#include <linux/sysfs.h>
#if __has_include(<linux/unaligned.h>)
#include <linux/unaligned.h>
#else
#include <asm/unaligned.h>
#endif
#include <linux/uuid.h>
#include <linux/workqueue.h>

#define TB_LEASE (20 * HZ)
#define TB_PERIOD msecs_to_jiffies(500)
#define TB_RESTORE_PERIOD msecs_to_jiffies(2000)
#define TB_FULL_C 101U
#define TB_STATUS 0x06000504U
#define TB_INPUT 0x06000800U
#define TB_TACH 0x06000704U
#define TB_RTC 0x06000788U
#define TB_NATIVE 0x06000790U
#define TB_DUTY 0x06000710U
#define TB_RPC_ATTEMPTS 6U
#define TB_SEND_ATTEMPTS 5U

enum tb_stage {
	TB_NONE, TB_CANARY, TB_NATIVE_GUARD, TB_PRE_IDLE, TB_FRAME_WRITE,
	TB_FRAME_READBACK, TB_POST_IDLE, TB_DOORBELL, TB_COMPLETION,
};

static const uuid_t tb_oem = UUID_INIT(0x884a63a0, 0x3285, 0x4120,
	0x83, 0xaa, 0xee, 0xc0, 0x08, 0xa0, 0xa5, 0x46);
static const uuid_t tb_packet = UUID_INIT(0x78b04d80, 0xd21d, 0x4986,
	0x8a, 0xcb, 0x46, 0x7b, 0x60, 0x24, 0x7a, 0xc5);

struct tb_data {
	struct ffa_device *oem, *packet;
	struct mutex lock;
	struct delayed_work tick;
	struct notifier_block reboot;
	unsigned long deadline;
	u16 base_rpm[2], rpm[2];
	unsigned int policy_deci_c, sent, skipped, restore_tries;
	bool active, changed, removing;
	int last_error, restore_error;
	unsigned int rpc_busy_retries, send_retries, recovered_sends;
	unsigned int readback_conflicts, native_conflicts, consecutive_busy;
	int last_retry_error;
	enum tb_stage stage, last_retry_stage;
	u8 conflict_frame[8], conflict_native[4];
	u8 mailbox, readback[8], write_reply[8], native_baseline[4];
};

static char *expected_serial;
static char *expected_bios;
static char *expected_uuid;
module_param(expected_serial, charp, 0400);
module_param(expected_bios, charp, 0400);
MODULE_PARM_DESC(expected_bios, "Required local BIOS identity captured during compatibility discovery");
module_param(expected_uuid, charp, 0400);
MODULE_PARM_DESC(expected_serial, "Required local DMI serial, captured during configuration");
MODULE_PARM_DESC(expected_uuid, "Required local DMI UUID, captured during configuration");

static bool tb_platform(void)
{
    const char *u = dmi_get_system_info(DMI_PRODUCT_UUID);
    return expected_serial && *expected_serial && expected_uuid && *expected_uuid &&
        dmi_match(DMI_SYS_VENDOR, "NVIDIA") &&
        dmi_match(DMI_PRODUCT_NAME, "NVIDIA_DGX_Spark") &&
        dmi_match(DMI_BOARD_NAME, "P4242") &&
        expected_bios && *expected_bios && dmi_match(DMI_BIOS_VERSION, expected_bios) &&
        dmi_match(DMI_PRODUCT_SERIAL, expected_serial) && u &&
        !strcasecmp(u, expected_uuid);
}

static bool tb_service(struct ffa_device *f)
{
	return f && f->ops && f->ops->info_ops && f->ops->msg_ops &&
		f->ops->info_ops->api_version_get &&
		f->ops->info_ops->api_version_get() == FFA_VERSION_1_2 &&
		f->ops->msg_ops->sync_send_receive2 && !f->mode_32bit &&
		f->vm_id == 0x8003 && f->properties == 0x0109;
}

static int tb_match(struct device *dev, const void *id)
{
	return uuid_equal(&to_ffa_dev(dev)->uuid, id);
}

static void tb_put(void *arg) { put_device(arg); }

/* FF-A BUSY means that this direct request was not accepted.  Retry only
 * BUSY/EAGAIN and only for a bounded interval; never hide another error. */
static int tb_rpc(struct tb_data *d, struct ffa_send_direct_data2 *m)
{
	struct ffa_send_direct_data2 request = *m;
	unsigned int i;
	int ret = 0;
	for (i = 0; i < TB_RPC_ATTEMPTS; i++) {
		*m = request;
		ret = d->oem->ops->msg_ops->sync_send_receive2(d->oem, m);
		if (ret != -EBUSY && ret != -EAGAIN)
			return ret;
		d->rpc_busy_retries++;
		if (i + 1 < TB_RPC_ATTEMPTS)
			usleep_range(3000, 6000);
	}
	return ret;
}

static int tb_read(struct tb_data *d, u32 addr, unsigned int n, u8 *out)
{
	struct ffa_send_direct_data2 m = { 0 };
	u8 *b = (u8 *)m.data;
	int ret;
	if (!((addr == TB_STATUS && n == 1) || (addr == TB_INPUT && n == 8) ||
	      (addr == TB_TACH && n == 4) || (addr == TB_RTC && n == 6) ||
	      (addr == TB_NATIVE && n == 4) || (addr == TB_DUTY && n == 3)))
		return -EPERM;
	b[0] = 12;
	put_unaligned_le32(addr, b + 1);
	put_unaligned_le32(n, b + 5);
	ret = tb_rpc(d, &m);
	if (!ret)
		memcpy(out, b, n);
	return ret;
}

static int tb_canary(struct tb_data *d)
{
	const u8 maxima[] = { 59, 59, 23, 31, 12, 99 };
	u8 v[6];
	unsigned int i;
	int ret = tb_read(d, TB_RTC, 6, v);
	if (ret)
		return ret;
	for (i = 0; i < ARRAY_SIZE(v); i++)
		if ((v[i] & 15) > 9 || (v[i] >> 4) > 9 ||
		    (v[i] >> 4) * 10 + (v[i] & 15) > maxima[i])
			return -EBADMSG;
	return v[3] && v[4] ? 0 : -EBADMSG;
}

static int tb_idle(struct tb_data *d, bool wait)
{
	unsigned int i;
	int ret;
	for (i = 0; i < (wait ? 100 : 1); i++) {
		ret = tb_read(d, TB_STATUS, 1, &d->mailbox);
		if (ret)
			return ret;
		if (!(d->mailbox & 3))
			return 0;
		if (wait)
			msleep(5);
	}
	return wait ? -ETIMEDOUT : -EBUSY;
}

static int tb_tach(struct tb_data *d)
{
	u8 v[4];
	int ret = tb_read(d, TB_TACH, 4, v);
	if (ret)
		return ret;
	d->rpm[0] = get_unaligned_le16(v);
	d->rpm[1] = get_unaligned_le16(v + 2);
	return d->rpm[0] >= 500 && d->rpm[0] <= 6000 &&
		d->rpm[1] >= 500 && d->rpm[1] <= 6000 ? 0 : -EBADMSG;
}

/* These are the only writable EC bytes: a fixed-format 8-byte temperature
 * report and the SAME command-0x10 doorbell used by the stock SoC firmware.
 * Setting fields is not execution proof; the caller must observe real RPM.
 */
static int tb_send_once(struct tb_data *d, unsigned int policy_deci_c)
{
	struct ffa_send_direct_data2 m = { 0 };
	u8 frame[8] = { 0x10 }, native[4], *b = (u8 *)m.data;
	int ret;
	if (policy_deci_c && (policy_deci_c < 300U || policy_deci_c > 1700U))
		return -ERANGE;
	d->stage = TB_CANARY;
	ret = tb_canary(d);
	if (ret)
		return ret;
	if (policy_deci_c) {
		d->stage = TB_NATIVE_GUARD;
		ret = tb_read(d, TB_NATIVE, 4, native);
		if (ret)
			return ret;
		if (memcmp(native, d->native_baseline, 4)) {
			d->native_conflicts++;
			memcpy(d->conflict_native, native, sizeof(native));
			return -ESTALE;
		}
	}
	d->stage = TB_PRE_IDLE;
	ret = tb_idle(d, false);
	if (ret)
		return ret;
	if (policy_deci_c)
		put_unaligned_le32(2730U + policy_deci_c, frame + 4);
	b[0] = 11;
	put_unaligned_le32(TB_INPUT, b + 1);
	put_unaligned_le32(sizeof(frame), b + 5);
	memcpy(b + 9, frame, sizeof(frame));
	d->stage = TB_FRAME_WRITE;
	ret = tb_rpc(d, &m);
	if (ret)
		return ret;
	d->stage = TB_FRAME_READBACK;
	ret = tb_read(d, TB_INPUT, sizeof(frame), d->readback);
	if (ret)
		return ret;
	if (memcmp(frame, d->readback, sizeof(frame))) {
		d->readback_conflicts++;
		memcpy(d->conflict_frame, d->readback, sizeof(d->readback));
		return -ESTALE;
	}
	d->stage = TB_POST_IDLE;
	ret = tb_idle(d, false);
	if (ret)
		return ret;
	memset(&m, 0, sizeof(m));
	b[0] = 9;
	put_unaligned_le32(TB_STATUS, b + 1);
	b[5] = 0x10;
	d->changed = true;
	d->stage = TB_DOORBELL;
	ret = tb_rpc(d, &m);
	memcpy(d->write_reply, b, sizeof(d->write_reply));
	d->sent++;
	if (ret)
		return ret;
	d->stage = TB_COMPLETION;
	return tb_idle(d, true);
}

static int tb_send(struct tb_data *d, unsigned int policy_deci_c)
{
	unsigned int i;
	int ret;
	for (i = 0; i < TB_SEND_ATTEMPTS; i++) {
		ret = tb_send_once(d, policy_deci_c);
		if (!ret) {
			if (i)
				d->recovered_sends++;
			d->stage = TB_NONE;
			return 0;
		}
		/* Recheck every original guard on each attempt.  A mismatched
		 * frame is never rung, and a persistent guard mismatch still stops. */
		if (ret != -EBUSY && ret != -EAGAIN && ret != -ESTALE)
			return ret;
		d->last_retry_error = ret;
		d->last_retry_stage = d->stage;
		if (i + 1 < TB_SEND_ATTEMPTS) {
			d->send_retries++;
			usleep_range(5000, 10000);
		}
	}
	return ret;
}

static int tb_restore(struct tb_data *d)
{
	int ret;
	if (!d->changed)
		return 0;
	ret = tb_send(d, 0);
	if (!ret) {
		d->changed = false;
		d->policy_deci_c = 0;
		d->deadline = 0;
	}
	d->restore_error = ret;
	return ret;
}

static void tb_tick(struct work_struct *work)
{
	struct tb_data *d = container_of(to_delayed_work(work), struct tb_data, tick);
	int ret;
	mutex_lock(&d->lock);
	if (d->active && time_after_eq(jiffies, d->deadline))
		d->active = false;
	if (d->active) {
		ret = tb_send(d, d->policy_deci_c);
		if (ret == -EBUSY || ret == -EAGAIN) {
			d->skipped++;
			d->consecutive_busy++;
			/* Leave the existing lease intact on a short busy interval,
			 * but stop rather than retain stale control indefinitely. */
			if (d->consecutive_busy >= 6) {
				d->last_error = ret;
				d->active = false;
			}
		} else if (ret) {
			d->last_error = ret;
			d->active = false;
		} else {
			d->consecutive_busy = 0;
			d->last_error = 0;
		}
	}
	if (!d->active && d->changed) {
		d->restore_tries++;
		ret = tb_restore(d);
		dev_info(&d->oem->dev, "thermal input restore=%d attempts=%u\n", ret, d->restore_tries);
	}
	if (!d->removing && (d->active || d->changed))
		mod_delayed_work(system_wq, &d->tick,
			d->active ? TB_PERIOD : TB_RESTORE_PERIOD);
	mutex_unlock(&d->lock);
}

static ssize_t status_show(struct device *dev, struct device_attribute *a, char *out)
{
	struct tb_data *d = dev_get_drvdata(dev);
	u8 native[4] = { 0 }, duty[3] = { 0 };
	int rt, rs, rn, rd;
	ssize_t len;
	mutex_lock(&d->lock);
	rt = tb_tach(d);
	rs = tb_idle(d, false);
	rn = tb_read(d, TB_NATIVE, 4, native);
	rd = tb_read(d, TB_DUTY, 3, duty);
	if (!rd && (duty[0] > 100 || duty[2] > 100))
		rd = -EBADMSG;
	len = sysfs_emit(out,
		"serial=%s active=%u changed=%u policy_c=%u policy_deci_c=%u rpm=%u,%u baseline_rpm=%u,%u tach_error=%d idle_error=%d native_error=%d native=%u,%u duty_error=%d duty_percent=%u,%u mailbox=%#x sent=%u skipped=%u last_error=%d restore_error=%d lease_ms=%u frame=%*phN write_reply=%*phN rpc_busy_retries=%u send_retries=%u recovered_sends=%u readback_conflicts=%u native_conflicts=%u consecutive_busy=%u last_retry_error=%d last_retry_stage=%u conflict_frame=%*phN conflict_native=%*phN\n",
		expected_serial, d->active, d->changed, d->policy_deci_c / 10U, d->policy_deci_c, d->rpm[0], d->rpm[1], d->base_rpm[0], d->base_rpm[1],
		rt, rs, rn, get_unaligned_le16(native), get_unaligned_le16(native + 2),
		rd, duty[0], duty[2], d->mailbox, d->sent, d->skipped, d->last_error, d->restore_error,
		d->deadline && time_before(jiffies, d->deadline) ? jiffies_to_msecs(d->deadline - jiffies) : 0,
		8, d->readback, 8, d->write_reply,
		d->rpc_busy_retries, d->send_retries, d->recovered_sends,
		d->readback_conflicts, d->native_conflicts, d->consecutive_busy,
		d->last_retry_error, d->last_retry_stage,
		8, d->conflict_frame, 4, d->conflict_native);
	mutex_unlock(&d->lock);
	return len;
}

static ssize_t tb_set_policy(struct device *dev, unsigned int value, size_t n)
{
	struct tb_data *d = dev_get_drvdata(dev);
	int ret;
	if (!capable(CAP_SYS_ADMIN))
		return -EPERM;
	if (value && (value < 300U || value > 1700U))
		return -ERANGE;
	mutex_lock(&d->lock);
	if (d->removing) { ret = -ENODEV; goto out; }
	if (!value) {
		d->active = false;
		ret = tb_restore(d);
		if (!ret)
			cancel_delayed_work(&d->tick);
		goto out;
	}
	ret = tb_send(d, value);
	if (ret) {
		/* A failed renewal must not tear down a still valid lease.
		 * Do not extend it until the caller obtains a successful send. */
		if ((ret == -EBUSY || ret == -EAGAIN) && d->active &&
		    time_before(jiffies, d->deadline)) {
			d->skipped++;
			mutex_unlock(&d->lock);
			return ret;
		}
		d->active = false;
		d->restore_error = tb_restore(d);
		if (d->changed)
			mod_delayed_work(system_wq, &d->tick, TB_PERIOD);
		goto out;
	}
	d->policy_deci_c = value;
	d->active = true;
	d->restore_tries = 0;
	d->consecutive_busy = 0;
	d->deadline = jiffies + TB_LEASE;
	mod_delayed_work(system_wq, &d->tick, TB_PERIOD);
out:
	d->last_error = ret;
	if (ret || !value)
		dev_info(dev, "policy_input_c=%u result=%d active=%u restore=%d\n", value, ret, d->active, d->restore_error);
	mutex_unlock(&d->lock);
	return ret ? ret : n;
}

static ssize_t boost_store(struct device *dev, struct device_attribute *a, const char *in, size_t n)
{
	unsigned int value;
	int ret = kstrtouint(in, 10, &value);
	if (ret)
		return ret;
	if (value && value != TB_FULL_C)
		return -ERANGE;
	return tb_set_policy(dev, value * 10U, n);
}

static ssize_t policy_deci_c_store(struct device *dev, struct device_attribute *a, const char *in, size_t n)
{
	unsigned int value;
	int ret = kstrtouint(in, 10, &value);
	if (ret)
		return ret;
	return tb_set_policy(dev, value, n);
}

static DEVICE_ATTR_RO(status);
static DEVICE_ATTR_WO(boost);
static DEVICE_ATTR_WO(policy_deci_c);
static struct attribute *tb_attrs[] = { &dev_attr_status.attr, &dev_attr_boost.attr, &dev_attr_policy_deci_c.attr, NULL };
static const struct attribute_group tb_group = { .attrs = tb_attrs };

static int tb_reboot(struct notifier_block *nb, unsigned long a, void *p)
{
	struct tb_data *d = container_of(nb, struct tb_data, reboot);
	mutex_lock(&d->lock); d->active = false; tb_restore(d); mutex_unlock(&d->lock);
	return NOTIFY_DONE;
}

static int tb_probe(struct ffa_device *f)
{
	struct tb_data *d;
	struct device *p;
	struct ffa_send_direct_data2 m = { 0 };
	u8 *b = (u8 *)m.data, native[4];
	int ret, i;
	if (!tb_platform() || !tb_service(f) || !uuid_equal(&f->uuid, &tb_oem))
		return -ENODEV;
	p = bus_find_device(&ffa_bus_type, NULL, &tb_packet, tb_match);
	if (!p)
		return -ENODEV;
	ret = devm_add_action_or_reset(&f->dev, tb_put, p);
	if (ret)
		return ret;
	if (!tb_service(to_ffa_dev(p)))
		return -ENODEV;
	d = devm_kzalloc(&f->dev, sizeof(*d), GFP_KERNEL);
	if (!d)
		return -ENOMEM;
	d->oem = f; d->packet = to_ffa_dev(p);
	mutex_init(&d->lock); INIT_DELAYED_WORK(&d->tick, tb_tick);
	dev_set_drvdata(&f->dev, d);
	/* One read-only capability transaction. Never bypass pending state 2. */
	b[0] = 2;
	ret = d->packet->ops->msg_ops->sync_send_receive2(d->packet, &m);
	if (ret || b[0] > 1)
		return ret ? ret : -EBUSY;
	memset(&m, 0, sizeof(m)); b[0] = 1; b[1] = 1; b[3] = 10;
	ret = d->packet->ops->msg_ops->sync_send_receive2(d->packet, &m);
	if (ret || get_unaligned_le32(b))
		return ret ? ret : -EREMOTEIO;
	for (i = 0; i < 30; i++) {
		memset(&m, 0, sizeof(m)); b[0] = 2;
		ret = d->packet->ops->msg_ops->sync_send_receive2(d->packet, &m);
		if (ret || b[0] != 2)
			break;
		msleep(10);
	}
	if (ret || b[0])
		return ret ? ret : -EIO;
	if (memcmp(b + 1, (u8[]){1, 0, 0xcf, 3, 0xfe, 0x10, 0xcf, 3, 0xfe, 0x10}, 10))
		return -EOPNOTSUPP;
	ret = tb_canary(d); if (ret) return ret;
	ret = tb_idle(d, false); if (ret) return ret;
	ret = tb_read(d, TB_NATIVE, 4, native); if (ret) return ret;
	if ((get_unaligned_le16(native) != 975 || get_unaligned_le16(native + 2) != 975) &&
	    (get_unaligned_le16(native) != 65535 || get_unaligned_le16(native + 2) != 65535))
		return -ESTALE;
	memcpy(d->native_baseline, native, sizeof(native));
	ret = tb_tach(d); if (ret) return ret;
	memcpy(d->base_rpm, d->rpm, sizeof(d->rpm));
	d->reboot.notifier_call = tb_reboot;
	ret = register_reboot_notifier(&d->reboot); if (ret) return ret;
	ret = sysfs_create_group(&f->dev.kobj, &tb_group);
	if (ret) { unregister_reboot_notifier(&d->reboot); return ret; }
	dev_info(&f->dev, "DGX Spark leased temperature-policy leased fan controller ready; inactive; rpm=%u,%u\n", d->rpm[0], d->rpm[1]);
	return 0;
}

static void tb_remove(struct ffa_device *f)
{
	struct tb_data *d = dev_get_drvdata(&f->dev);
	sysfs_remove_group(&f->dev.kobj, &tb_group);
	unregister_reboot_notifier(&d->reboot);
	mutex_lock(&d->lock); d->removing = true; d->active = false; mutex_unlock(&d->lock);
	cancel_delayed_work_sync(&d->tick);
	mutex_lock(&d->lock);
	d->restore_error = tb_restore(d);
	dev_info(&f->dev, "remove restore=%d changed=%u\n", d->restore_error, d->changed);
	mutex_unlock(&d->lock);
}

static const struct ffa_device_id tb_ids[] = {
	{ UUID_INIT(0x884a63a0, 0x3285, 0x4120, 0x83, 0xaa, 0xee, 0xc0, 0x08, 0xa0, 0xa5, 0x46) }, {}
};
static struct ffa_driver tb_driver = { .name = "dgx-spark-fan", .probe = tb_probe,
	.remove = tb_remove, .id_table = tb_ids };
static int __init tb_init(void) { return tb_platform() ? ffa_register(&tb_driver) : -ENODEV; }
static void __exit tb_exit(void) { ffa_unregister(&tb_driver); }
module_init(tb_init); module_exit(tb_exit);
MODULE_LICENSE("GPL");
MODULE_AUTHOR("DGX Spark Fan Control Suite contributors");
MODULE_DESCRIPTION("DGX Spark temperature-policy fan controller with host lease");
MODULE_VERSION("0.4.1");
