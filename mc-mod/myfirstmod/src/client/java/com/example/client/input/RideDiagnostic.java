package com.example.client.input;

import com.example.entity.PlaneEntity;
import net.fabricmc.fabric.api.client.event.lifecycle.v1.ClientTickEvents;
import net.minecraft.client.Minecraft;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.phys.BlockHitResult;
import net.minecraft.world.phys.EntityHitResult;
import net.minecraft.world.phys.HitResult;

/**
 * 临时诊断：玩家按下右键的边沿，打印准星命中的目标和附近飞机的真实状态，
 * 用来定位“右键点不中飞机”的根因。定位后可删除。
 */
public class RideDiagnostic {

    private static boolean prevUseDown = false;

    public static void init() {
        ClientTickEvents.END_CLIENT_TICK.register(RideDiagnostic::onTick);
    }

    private static void onTick(Minecraft client) {
        if (client.player == null || client.level == null) {
            prevUseDown = false;
            return;
        }
        boolean down = client.options.keyUse.isDown();
        boolean rising = down && !prevUseDown;
        prevUseDown = down;
        if (!rising) return;

        HitResult hit = client.hitResult;
        String hitDesc;
        if (hit == null) {
            hitDesc = "null";
        } else if (hit.getType() == HitResult.Type.ENTITY) {
            Entity e = ((EntityHitResult) hit).getEntity();
            hitDesc = "ENTITY " + e.getType() + " id=" + e.getId()
                    + " bb=" + e.getBoundingBox().toString()
                    + " pickable=" + e.isPickable() + " invis=" + e.isInvisible();
        } else if (hit.getType() == HitResult.Type.BLOCK) {
            BlockHitResult b = (BlockHitResult) hit;
            hitDesc = "BLOCK pos=" + b.getBlockPos() + " face=" + b.getDirection();
        } else {
            hitDesc = "MISS";
        }

        StringBuilder sb = new StringBuilder();
        sb.append("[诊断] 右键! 准星命中=").append(hitDesc);
        sb.append(" | 玩家=").append(client.player.position().toString());
        int n = 0;
        for (Entity e : client.level.entitiesForRendering()) {
            if (e instanceof PlaneEntity plane) {
                double dist = e.distanceTo(client.player);
                if (dist > 12) continue;
                n++;
                sb.append("\n   飞机#").append(plane.getId())
                        .append(" dist=").append(String.format("%.1f", dist))
                        .append(" pos=").append(plane.position().toString())
                        .append(" bb=").append(plane.getBoundingBox().toString())
                        .append(" onGround=").append(plane.onGround())
                        .append(" pickable=").append(plane.isPickable())
                        .append(" invis=").append(plane.isInvisible())
                        .append(" passengers=").append(plane.getPassengers().size());
            }
        }
        if (n == 0) sb.append(" | (12格内无飞机)");
        com.example.ExampleMod.LOGGER.info(sb.toString());
    }
}
