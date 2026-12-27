package com.example.client.input;

import com.example.entity.PlaneEntity;
import com.example.network.PlaneInputC2SPayload;
import net.fabricmc.fabric.api.client.event.lifecycle.v1.ClientTickEvents;
import net.fabricmc.fabric.api.client.networking.v1.ClientPlayNetworking;
import net.minecraft.client.Minecraft;
import net.minecraft.util.Mth;
import net.minecraft.world.entity.Entity;

/**
 * 客户端输入采集器。
 *
 * 每 tick 检查玩家是否骑着飞机：
 *   - W/S → 油门增减
 *   - 鼠标上下 → 俯仰（pitch），鼠标左右 → 滚转（roll）
 *   - 滚转会自动回正
 * 然后把当前操控值打包发给服务器。
 */
public class PlaneInputHandler {

    // 鼠标移动累积量（由 MouseMixin 每帧写入）
    private static double mouseDeltaX = 0;
    private static double mouseDeltaY = 0;

    // 客户端维护的当前操控值
    private static float throttle = 0F;
    private static float pitch = 0F;
    private static float roll = 0F;

    private static final float PITCH_SENS = 0.12F;
    private static final float ROLL_SENS = 0.08F;

    public static void init() {
        ClientTickEvents.END_CLIENT_TICK.register(PlaneInputHandler::onClientTick);
    }

    /** MouseMixin 调用：把这一帧的鼠标位移累积进来。 */
    public static void addMouseDelta(double dx, double dy) {
        mouseDeltaX += dx;
        mouseDeltaY += dy;
    }

    private static void onClientTick(Minecraft client) {
        if (client.player == null) {
            reset();
            return;
        }
        Entity vehicle = client.player.getVehicle();
        if (!(vehicle instanceof PlaneEntity plane)) {
            reset();
            return;
        }

        // 1. 油门：W 增加，S 减少
        if (client.options.keyUp.isDown()) {
            throttle = Math.min(1F, throttle + 0.02F);
        }
        if (client.options.keyDown.isDown()) {
            throttle = Math.max(0F, throttle - 0.02F);
        }

        // 2. 鼠标 → 俯仰 / 滚转
        // 鼠标上移（dy 为负）→ pitch 减小 → 机头抬起
        pitch += (float) (-mouseDeltaY * PITCH_SENS);
        pitch = clamp(pitch, -60F, 60F);
        // 鼠标右移 → 右滚
        roll += (float) (mouseDeltaX * ROLL_SENS);
        roll = clamp(roll, -55F, 55F);
        // 不移动鼠标时自动回正
        roll *= 0.9F;
        if (Math.abs(roll) < 0.1F) roll = 0F;

        // 3. 让玩家视角平滑跟随飞机朝向。
        // 关键：只设 yRot/xRot，不覆盖 yRotO/xRotO，这样 MC 会在两个 game tick 之间
        // 做 60fps 帧间插值，不会每 tick 硬切造成“转视角就抖动/左右摇摆”。
        // 再用 lerp 向目标值靠拢，进一步消除服务器同步延迟带来的顿挫。
        float targetYaw = plane.getYRot();
        float targetPitch = plane.getXRot();
        client.player.setYRot(lerpYaw(client.player.getYRot(), targetYaw, 0.6F));
        client.player.setXRot(Mth.lerp(0.6F, client.player.getXRot(), targetPitch));
        client.player.setYBodyRot(client.player.getYRot());

        // 4. 把操控值发给服务器
        ClientPlayNetworking.send(new PlaneInputC2SPayload(throttle, pitch, roll));

        // 5. 清空本帧累积
        mouseDeltaX = 0;
        mouseDeltaY = 0;
    }

    private static void reset() {
        mouseDeltaX = 0;
        mouseDeltaY = 0;
    }

    private static float clamp(float v, float min, float max) {
        return v < min ? min : (v > max ? max : v);
    }

    // 偏航角线性插值，自动走最短方向（处理 0°/360° 环绕，避免跨零时镜头反向大转）
    private static float lerpYaw(float from, float to, float t) {
        float diff = Mth.wrapDegrees(to - from);
        return from + diff * t;
    }
}
