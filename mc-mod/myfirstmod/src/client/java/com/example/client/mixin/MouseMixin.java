package com.example.client.mixin;

import com.example.client.input.PlaneInputHandler;
import com.example.entity.PlaneEntity;
import net.minecraft.client.Minecraft;
import net.minecraft.client.MouseHandler;
import org.spongepowered.asm.mixin.Final;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.Shadow;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

/**
 * 拦截鼠标视角转动。
 *
 * 1.21 中鼠标位移累积在 MouseHandler.accumulatedDX / accumulatedDY 字段里，
 * turnPlayer 每帧消费它们来转动视角。当玩家骑着飞机时，我们拦截默认行为，
 * 把累积的位移取出来交给 PlaneInputHandler，转成飞机的俯仰和滚转输入。
 */
@Mixin(MouseHandler.class)
public class MouseMixin {

    @Shadow @Final private Minecraft minecraft;
    @Shadow private double accumulatedDX;
    @Shadow private double accumulatedDY;

    @Inject(method = "turnPlayer", at = @At("HEAD"), cancellable = true)
    private void planeMod$onTurnPlayer(double partialTick, CallbackInfo ci) {
        // 只有骑着飞机才拦截
        if (minecraft.player == null || !(minecraft.player.getVehicle() instanceof PlaneEntity)) {
            return;
        }

        // 用和原版同样的灵敏度算法计算有效位移
        double sens = this.minecraft.options.sensitivity().get() * 0.6 + 0.2;
        double accel = sens * sens * sens * 8.0;
        double dx = this.accumulatedDX * accel;
        double dy = this.accumulatedDY * accel;

        // 交给输入处理器
        PlaneInputHandler.addMouseDelta(dx, dy);

        // 清空累积量，避免重复处理
        this.accumulatedDX = 0;
        this.accumulatedDY = 0;

        // 取消默认的玩家视角转动
        ci.cancel();
    }
}
