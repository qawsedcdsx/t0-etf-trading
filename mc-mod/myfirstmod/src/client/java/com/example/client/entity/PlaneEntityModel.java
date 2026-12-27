package com.example.client.entity;

import net.minecraft.client.model.EntityModel;
import net.minecraft.client.model.geom.ModelPart;
import net.minecraft.client.model.geom.PartPose;
import net.minecraft.client.model.geom.builders.CubeListBuilder;
import net.minecraft.client.model.geom.builders.LayerDefinition;
import net.minecraft.client.model.geom.builders.MeshDefinition;
import net.minecraft.client.model.geom.builders.PartDefinition;

/**
 * 精细飞机模型（用代码拼装）。
 * 机头朝 +Z 方向。部件包括：机身、机头、座舱、主翼、水平尾翼、
 * 垂直尾翼、可旋转螺旋桨、左右起落架。
 */
public class PlaneEntityModel extends EntityModel<PlaneEntityRenderState> {

    private final ModelPart propeller;

    public PlaneEntityModel(ModelPart root) {
        super(root);
        this.propeller = root.getChild("propeller");
    }

    public static LayerDefinition createBodyLayer() {
        MeshDefinition mesh = new MeshDefinition();
        PartDefinition root = mesh.getRoot();

        // 机身（主体）
        root.addOrReplaceChild("body",
                CubeListBuilder.create().texOffs(0, 0)
                        .addBox(-2.0F, -2.0F, -7.0F, 4.0F, 4.0F, 14.0F),
                PartPose.offset(0.0F, 0.0F, 0.0F));

        // 机头（略收窄）
        root.addOrReplaceChild("nose",
                CubeListBuilder.create().texOffs(36, 0)
                        .addBox(-1.5F, -1.5F, 7.0F, 3.0F, 3.0F, 2.0F),
                PartPose.offset(0.0F, 0.0F, 0.0F));

        // 座舱（机身上部的玻璃罩）
        root.addOrReplaceChild("cockpit",
                CubeListBuilder.create().texOffs(0, 18)
                        .addBox(-1.5F, -3.2F, -2.0F, 3.0F, 1.2F, 5.0F),
                PartPose.offset(0.0F, 0.0F, 0.0F));

        // 主翼（大面积，机身中部）
        root.addOrReplaceChild("main_wing",
                CubeListBuilder.create().texOffs(0, 24)
                        .addBox(-9.0F, -0.4F, -3.0F, 18.0F, 0.8F, 6.0F),
                PartPose.offset(0.0F, 0.0F, 0.0F));

        // 水平尾翼（机尾，较小）
        root.addOrReplaceChild("tail_wing",
                CubeListBuilder.create().texOffs(48, 18)
                        .addBox(-4.0F, -0.4F, -8.0F, 8.0F, 0.8F, 3.0F),
                PartPose.offset(0.0F, 0.0F, 0.0F));

        // 垂直尾翼（机尾上方竖立）
        root.addOrReplaceChild("vertical_tail",
                CubeListBuilder.create().texOffs(36, 5)
                        .addBox(-0.5F, -4.0F, -8.0F, 1.0F, 3.0F, 4.0F),
                PartPose.offset(0.0F, 0.0F, 0.0F));

        // 螺旋桨（机头前方，setupAnim 中绕 Z 轴旋转）
        root.addOrReplaceChild("propeller",
                CubeListBuilder.create().texOffs(0, 30)
                        .addBox(-0.3F, -3.5F, 8.5F, 0.6F, 7.0F, 1.5F),
                PartPose.offset(0.0F, 0.0F, 0.0F));

        // 左起落架
        root.addOrReplaceChild("gear_left",
                CubeListBuilder.create().texOffs(16, 30)
                        .addBox(0.5F, 1.5F, -1.0F, 1.0F, 1.5F, 1.0F),
                PartPose.offset(0.0F, 0.0F, 0.0F));

        // 右起落架
        root.addOrReplaceChild("gear_right",
                CubeListBuilder.create().texOffs(16, 30)
                        .addBox(-1.5F, 1.5F, -1.0F, 1.0F, 1.5F, 1.0F),
                PartPose.offset(0.0F, 0.0F, 0.0F));

        return LayerDefinition.create(mesh, 64, 64);
    }

    @Override
    public void setupAnim(PlaneEntityRenderState state) {
        // 螺旋桨旋转：油门越大转得越快
        this.propeller.zRot = state.tickTime * (0.3F + state.throttle * 2.5F);
    }
}
