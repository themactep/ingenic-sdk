#ifndef SENSOR_INFO_H
#define SENSOR_INFO_H

#include <linux/math64.h>
#include <linux/types.h>

struct sensor_info {
	const char *name;
	unsigned int chip_id;
	const char *version;
	int min_fps;
	int max_fps;
	unsigned int chip_i2c_addr;
	int width;
	int height;
	int rst_gpio;
	int pwdn_gpio;        /* power-down GPIO (-1 = not used) */
	int boot;             /* boot mode (0=linear, 1=WDR, 2=60fps crop) */
	int mclk;             /* clock source (0=MCLK0, 1=MCLK1, 2=MCLK2) */
	int video_interface;  /* 0=MIPI, 1=DVP */
	int i2c_adapter;      /* I2C bus number */
	void *priv;           /* Private data for proc context */
};

void sensor_common_init(struct sensor_info *info);
void sensor_common_update(struct sensor_info *info, int rst_gpio, int pwdn_gpio,
			  int boot, int mclk, int video_interface,
			  int i2c_adapter);

/*
 * fps is (num << 16) | den. Return clk * den / div / num. The product is
 * 64 bit: clk * den does not fit in 32 bits for rates such as 30000/1001.
 */
static inline unsigned int sensor_fps_scale(unsigned int clk, unsigned int div, int fps)
{
	u64 t = (u64)clk * (fps & 0xffff);

	return (unsigned int)div_u64(div_u64(t, div), (unsigned int)fps >> 16);
}

#endif // SENSOR_INFO_H
