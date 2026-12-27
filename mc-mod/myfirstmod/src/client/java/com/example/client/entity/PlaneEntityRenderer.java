package com.example.client.entity;

import com.example.ExampleMod;
import com.example.entity.PlaneEntity;
import com.mojang.blaze3d.vertex.PoseStack;
import com.mojang.math.Axis;
import net.minecraft.client.renderer.SubmitNodeCollector;
import net.minecraft.client.renderer.entity.EntityRenderer;
import net.minecraft.client.renderer.entity.EntityRendererProvider;
import net.minecraft.client.renderer.rendertype.RenderType;
import net.minecraft.client.renderer.rendertype.RenderTypes;
import net.minecraft.client.renderer.state.CameraRenderState;
import net.minecraft.client.renderer.texture.OverlayTexture;
import net.minecraft.resources.Identifier;
import net.minecraft.util.Mth;

/**
 * 飞机渲染器。负责把实体的姿态（偏航 yaw、俯仰 pitch、滚转 roll）
 * 应用到模型上，然后画出模型。
 *
 * roll（滚转）是 MC 实体默认没有的，必须在这里手动绕 Z 轴旋转。
 * 1.21 渲染管线：在 submit() 里通过 collector.submitModel(...) 提交模型。
 */
public class PlaneEntityRenderer extends EntityRenderer<PlaneEntity, PlaneEntityRenderState> {

    private static final Identifier TEXTURE = ExampleMod.id("textures/entity/plane.png");
    private final PlaneEntityModel model;

    public PlaneEntityRenderer(EntityRendererProvider.Context context) {
        super(context);
        this.model = new PlaneEntityModel(context.bakeLayer(ModEntityModelLayers.PLANE));
        this.shadowRadius = 1.2F;
    }

    @Override
    public PlaneEntityRenderState createRenderState() {
        return new PlaneEntityRenderState();
    }

    @Override
    public void extractRenderState(PlaneEntity entity, PlaneEntityRenderState state, float tickDelta) {
        super.extractRenderState(entity, state, tickDelta);
        // 把实体的姿态提取到渲染状态（带插值）
        state.yaw = Mth.lerp(tickDelta, entity.yRotO, entity.getYRot());
        state.pitch = Mth.lerp(tickDelta, entity.xRotO, entity.getXRot());
        state.roll = entity.getRoll();
        state.tickTime = entity.tickCount + tickDelta;
        state.throttle = entity.getThrottle();
    }

    @Override
    public void submit(PlaneEntityRenderState state, PoseStack pose, SubmitNodeCollector collector, CameraRenderState camera) {
        pose.pushPose();

        // 放大模型：ModelPart.addBox 的单位是 1/16 格，原模型太小，放大 3 倍。
        pose.scale(3.0F, 3.0F, 3.0F);

        // 1. 偏航（朝向）—— MC 惯例取负
        pose.mulPose(Axis.YP.rotationDegrees(-state.yaw));
        // 2. 俯仰（抬头/低头）
        pose.mulPose(Axis.XP.rotationDegrees(state.pitch));
        // 3. 滚转（机身倾斜）—— 这是飞机真实感的关键
        pose.mulPose(Axis.ZP.rotationDegrees(state.roll));

        // MC 模型坐标 Y 向下，需要翻转
        pose.scale(-1.0F, -1.0F, 1.0F);
        // 关键：让模型底部（起落架，model y=+3）对齐实体脚部（碰撞箱底部）。
        // 变换链：world_y = -scale * (model_y + T)，令 model_y=3 → world_y=0，得 T = -3。
        // 之前 T=-0.5 导致飞机下半截埋进地里 0.47 格，右键点到的是地面方块。
        pose.translate(0.0F, -3.0F, 0.0F);

        // 驱动模型动画（螺旋桨旋转）并提交模型到渲染队列
        // 注意：8 参 submitModel 的第7个 int 是 outlineColor（不是 tint）！
        // 传 0 = 不绘制发光轮廓，走正常纹理渲染。传非0（如 0xFFFFFFFF）会触发白色 outline，导致模型纯白。
        this.model.setupAnim(state);
        RenderType renderType = this.model.renderType(TEXTURE);
        collector.submitModel(this.model, state, pose, renderType, state.lightCoords, OverlayTexture.NO_OVERLAY, 0, null);

        pose.popPose();

        // 提交名字标签等（在世界坐标系，不受上面旋转影响）
        super.submit(state, pose, collector, camera);
    }
}
