// SPDX-License-Identifier: GPL-2.0-only
/* Explicitly read-only EC capability/floor probe. No policy setter, arbitrary
 * address interface, writable sysfs attribute, worker or firmware operation. */
#include <linux/arm_ffa.h>
#include <linux/delay.h>
#include <linux/device.h>
#include <linux/dmi.h>
#include <linux/errno.h>
#include <linux/module.h>
#include <linux/slab.h>
#include <linux/string.h>
#include <linux/sysfs.h>
#if __has_include(<linux/unaligned.h>)
#include <linux/unaligned.h>
#else
#include <asm/unaligned.h>
#endif
#include <linux/uuid.h>

static char *expected_serial, *expected_uuid, *expected_bios, *expected_family;
module_param(expected_serial, charp, 0400);
module_param(expected_uuid, charp, 0400);
module_param(expected_bios, charp, 0400);
module_param(expected_family, charp, 0400);
static const uuid_t packet_uuid=UUID_INIT(0x78b04d80,0xd21d,0x4986,0x8a,0xcb,0x46,0x7b,0x60,0x24,0x7a,0xc5);
struct fp_data { u8 capability[10]; u16 upper, lower; unsigned int transactions; };
static bool identity_matches(void)
{
 const char *u=dmi_get_system_info(DMI_PRODUCT_UUID);
 return expected_serial && *expected_serial && expected_uuid && *expected_uuid &&
  expected_bios && *expected_bios && expected_family &&
  (!strcmp(expected_family,"current") || !strcmp(expected_family,"legacy")) &&
  dmi_match(DMI_SYS_VENDOR,"NVIDIA") && dmi_match(DMI_PRODUCT_NAME,"NVIDIA_DGX_Spark") &&
  dmi_match(DMI_BOARD_NAME,"P4242") && dmi_match(DMI_PRODUCT_SERIAL,expected_serial) &&
  dmi_match(DMI_BIOS_VERSION,expected_bios) && u && !strcasecmp(u,expected_uuid);
}
static int exchange(struct ffa_device *f, struct ffa_send_direct_data2 *message)
{
 struct ffa_send_direct_data2 saved=*message;int i,ret;
 for(i=0;i<6;i++) {
  *message=saved;ret=f->ops->msg_ops->sync_send_receive2(f,message);
  if(ret!=-EBUSY && ret!=-EAGAIN)return ret;
  if(i<5)usleep_range(3000,6000);
 }
 return ret;
}
static int read_packet(struct ffa_device *f,struct fp_data *d,u8 opcode,u8 count,u8 *out)
{
 struct ffa_send_direct_data2 message={0};u8 *b=(u8 *)message.data;int ret,i;
 /* This is the entire opcode allowlist. Setter operations 3/5 are impossible. */
 if(opcode!=1 && opcode!=2 && opcode!=4)return -EPERM;
 b[0]=2;ret=exchange(f,&message);d->transactions++;
 if(ret || b[0]>1)return ret ? ret : -EBUSY;
 memset(&message,0,sizeof(message));b[0]=1;b[1]=opcode;b[3]=count;
 ret=exchange(f,&message);d->transactions++;
 if(ret || get_unaligned_le32(b))return ret ? ret : -EREMOTEIO;
 for(i=0;i<30;i++) {
  memset(&message,0,sizeof(message));b[0]=2;ret=exchange(f,&message);d->transactions++;
  if(ret || b[0]!=2)break;
  msleep(10);
 }
 if(ret || b[0])return ret ? ret : -EIO;
 memcpy(out,b+1,count);return 0;
}
static ssize_t status_show(struct device *device,struct device_attribute *attribute,char *out)
{
 struct fp_data *d=dev_get_drvdata(device);
 return sysfs_emit(out,"read_only=1 policy_writes=0 family=%s capability=%*phN upper=%u lower=%u transactions=%u\n",expected_family,10,d->capability,d->upper,d->lower,d->transactions);
}
static DEVICE_ATTR_RO(status);
static struct attribute *fp_attributes[]={&dev_attr_status.attr,NULL};
static const struct attribute_group fp_group={.attrs=fp_attributes};
static int fp_probe(struct ffa_device *f)
{
 struct fp_data *d;u8 limits[2];int ret;
 const u8 current_capability[10]={1,0,0xcf,3,0xfe,0x10,0xcf,3,0xfe,0x10};
 const u8 legacy[10]={1,0,0xec,4,0x28,0x23,0x62,7,0xbc,0x34};
 if(!identity_matches() || !uuid_equal(&f->uuid,&packet_uuid) || !f->ops ||
  !f->ops->info_ops || !f->ops->msg_ops || !f->ops->info_ops->api_version_get ||
  f->ops->info_ops->api_version_get()!=FFA_VERSION_1_2 || !f->ops->msg_ops->sync_send_receive2 ||
  f->mode_32bit || f->vm_id!=0x8003 || f->properties!=0x0109)return -ENODEV;
 d=devm_kzalloc(&f->dev,sizeof(*d),GFP_KERNEL);if(!d)return -ENOMEM;
 ret=read_packet(f,d,1,10,d->capability);if(ret)return ret;
 if(memcmp(d->capability,!strcmp(expected_family,"current")?current_capability:legacy,10))return -EOPNOTSUPP;
 ret=read_packet(f,d,2,2,limits);if(ret)return ret;d->upper=get_unaligned_le16(limits);
 ret=read_packet(f,d,4,2,limits);if(ret)return ret;d->lower=get_unaligned_le16(limits);
 dev_set_drvdata(&f->dev,d);return sysfs_create_group(&f->dev.kobj,&fp_group);
}
static void fp_remove(struct ffa_device *f) { sysfs_remove_group(&f->dev.kobj,&fp_group); }
static const struct ffa_device_id fp_ids[]={ {UUID_INIT(0x78b04d80,0xd21d,0x4986,0x8a,0xcb,0x46,0x7b,0x60,0x24,0x7a,0xc5)},{} };
static struct ffa_driver fp_driver={.name="dgx-spark-fan-probe",.probe=fp_probe,.remove=fp_remove,.id_table=fp_ids};
static int __init fp_init(void) { return identity_matches()?ffa_register(&fp_driver):-ENODEV; }
static void __exit fp_exit(void) { ffa_unregister(&fp_driver); }
module_init(fp_init);module_exit(fp_exit);
MODULE_LICENSE("GPL");MODULE_VERSION("0.1.0");
MODULE_DESCRIPTION("Identity-bound read-only DGX Spark EC capability probe");
