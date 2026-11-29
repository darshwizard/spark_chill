#include <cstdio>
#include <cstdlib>
#include <ctime>
__global__ void k(float *o,int it){float a=threadIdx.x*1e-3f,b=1.0001f,c=0.9999f;
 for(int i=0;i<it;i++){a=fmaf(a,b,c);b=fmaf(b,c,a);c=fmaf(c,a,b);} o[blockIdx.x*blockDim.x+threadIdx.x]=a+b+c;}
int main(int argc,char**argv){int secs=argc>1?atoi(argv[1]):30;float*o;int nb=48*64;cudaMalloc(&o,nb*256*4);
 time_t t0=time(0);long n=0;while(time(0)-t0<secs){k<<<nb,256>>>(o,20000);cudaDeviceSynchronize();n++;}
 printf("launches=%ld\n",n);return 0;}
