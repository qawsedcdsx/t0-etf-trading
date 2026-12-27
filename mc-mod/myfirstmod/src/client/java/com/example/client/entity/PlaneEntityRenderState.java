package com.example.client.entity;

import net.minecraft.client.renderer.entity.state.EntityRenderState;

/**
 * 飞机的渲染状态。1.21.2+ 把实体数据提取到 RenderState，
 * 渲染线程只读这个对象，不直接碰实体，避免并发问题。
 */
public class PlaneEntityRenderState extends EntityRenderState {
    public float yaw;
    public float pitch;
    public float roll;
    public float tickTime;
    public float throttle;
}
