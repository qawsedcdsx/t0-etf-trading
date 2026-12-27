package com.example.entity;

import net.minecraft.network.syncher.EntityDataAccessor;
import net.minecraft.network.syncher.EntityDataSerializers;
import net.minecraft.network.syncher.SynchedEntityData;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.InteractionResult;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.entity.MoverType;
import net.minecraft.world.entity.player.Player;
import net.minecraft.world.damagesource.DamageSource;
import net.minecraft.world.level.Level;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.level.storage.ValueInput;
import net.minecraft.world.level.storage.ValueOutput;
import net.minecraft.world.phys.Vec3;

/**
 * 飞机实体。
 *
 * 服务器端负责物理（速度、朝向、位置），客户端负责渲染和输入采集。
 * 操控参数（油门/俯仰/滚转）通过 SynchedEntityData 从服务器同步到所有客户端，
 * 客户端则把玩家的键鼠输入通过网络包发给服务器。
 */
public class PlaneEntity extends Entity {

    // —— 同步给客户端的状态 ——
    private static final EntityDataAccessor<Float> DATA_THROTTLE =
            SynchedEntityData.defineId(PlaneEntity.class, EntityDataSerializers.FLOAT);
    private static final EntityDataAccessor<Float> DATA_PITCH =
            SynchedEntityData.defineId(PlaneEntity.class, EntityDataSerializers.FLOAT);
    private static final EntityDataAccessor<Float> DATA_ROLL =
            SynchedEntityData.defineId(PlaneEntity.class, EntityDataSerializers.FLOAT);

    // 最大飞行速度（格/ tick）
    private static final float MAX_SPEED = 0.9F;
    // 重力
    private static final float GRAVITY = 0.04F;
    // 升力系数：速度越快升力越大
    private static final float LIFT_FACTOR = 0.045F;

    // 当前速度（服务器端维护，不同步，客户端用插值位置即可）
    private float speed = 0F;

    public PlaneEntity(EntityType<? extends PlaneEntity> type, Level level) {
        super(type, level);
        this.setNoGravity(true); // 我们自己算物理，关掉原版重力
    }

    @Override
    protected void defineSynchedData(SynchedEntityData.Builder builder) {
        builder.define(DATA_THROTTLE, 0F);
        builder.define(DATA_PITCH, 0F);
        builder.define(DATA_ROLL, 0F);
    }

    // 飞机不会受伤（1.21 Entity 新增的抽象方法，必须实现）
    @Override
    public boolean hurtServer(ServerLevel level, DamageSource source, float amount) {
        return false;
    }

    // 关键：Entity.isPickable() 默认返回 false，导致准星射线拾取会跳过飞机，
    // 右键永远命中地面方块而不是飞机。必须 override 成 true 才能被点中/骑乘。
    @Override
    public boolean isPickable() {
        return true;
    }

    // —— 右键骑乘 ——
    @Override
    public InteractionResult interactAt(Player player, Vec3 hitPos, InteractionHand hand) {
        com.example.ExampleMod.LOGGER.info("[飞机] interactAt 被调用! 服务器端={} 玩家={} 已在骑乘={} 飞机乘客数={}",
                !this.level().isClientSide(), player.getName().getString(), player.isPassenger(), this.getPassengers().size());
        if (!this.level().isClientSide()) {
            boolean ok = player.startRiding(this);
            com.example.ExampleMod.LOGGER.info("[飞机] startRiding 返回={} 骑乘后玩家在骑={} 飞机乘客数={}",
                    ok, player.isPassenger(), this.getPassengers().size());
        }
        return InteractionResult.SUCCESS;
    }

    // 谁在控制飞机（第一个乘客）
    @Override
    public LivingEntity getControllingPassenger() {
        Entity first = this.getFirstPassenger();
        return first instanceof LivingEntity living ? living : null;
    }

    // 乘客骑乘位置。默认 getPassengerAttachmentPoint 用 AT_HEIGHT（原点 + 碰撞箱高度 1.6），
    // 会把玩家放到机顶上、眼睛飘在 +3.2。这里手动下移，让玩家坐进驾驶舱：
    // 玩家站立眼高约 1.62，脚放在原点 -0.5 → 眼睛约在原点 +1.1（座舱盖高度），
    // 前方机鼻在 +0.5 以下，视线刚好越过机鼻，是真实的座舱视角。
    @Override
    public Vec3 getPassengerRidingPosition(Entity passenger) {
        return this.position().add(0.0, -0.5, 0.0);
    }

    // —— 服务器收到客户端输入后调用，更新操控状态 ——
    public void setControlInput(float throttle, float pitch, float roll) {
        this.entityData.set(DATA_THROTTLE, clamp(throttle, 0F, 1F));
        this.entityData.set(DATA_PITCH, clamp(pitch, -60F, 60F));
        this.entityData.set(DATA_ROLL, clamp(roll, -55F, 55F));
    }

    // —— 物理（只在服务器跑）——
    @Override
    public void tick() {
        super.tick();
        if (!this.level().isClientSide()) {
            // 临时诊断：每 20 tick 打印一次飞机状态
            if (this.tickCount % 20 == 0) {
                StringBuilder sb = new StringBuilder("[诊断] 飞机#" + this.getId()
                        + " pos=" + this.position()
                        + " bb=" + this.getBoundingBox()
                        + " onGround=" + this.onGround()
                        + " speed=" + this.speed
                        + " passengers=" + this.getPassengers().size());
                for (Entity p : this.getPassengers()) {
                    sb.append("\n   乘客 pos=").append(p.position())
                      .append(" eyeY=").append(p.getEyeY())
                      .append(" ridingPos=").append(this.getPassengerRidingPosition(p));
                }
                com.example.ExampleMod.LOGGER.info(sb.toString());
            }
            updateFlightPhysics();
        }
    }

    private void updateFlightPhysics() {
        float throttle = this.entityData.get(DATA_THROTTLE);
        float pitch = this.entityData.get(DATA_PITCH);
        float roll = this.entityData.get(DATA_ROLL);

        // 1. 油门平滑过渡到目标速度
        float targetSpeed = throttle * MAX_SPEED;
        this.speed += (targetSpeed - this.speed) * 0.06F;

        // 2. 滚转产生偏航（转弯）：右滚(roll>0) → 机头右转(yaw 减小)
        float yaw = this.getYRot();
        yaw += -roll * 0.025F;
        this.setYRot(yaw);
        this.setYHeadRot(yaw);

        // 3. 根据 yaw + pitch 算前进方向向量
        double radYaw = Math.toRadians(yaw);
        double radPitch = Math.toRadians(pitch);
        double fx = -Math.sin(radYaw) * Math.cos(radPitch);
        double fy = Math.sin(radPitch);
        double fz = Math.cos(radYaw) * Math.cos(radPitch);

        // 4. 升力随速度增加，抵消部分重力；速度太低升力不足会掉高度（失速感）
        float lift = this.speed * LIFT_FACTOR;
        double vy = fy * this.speed + lift - GRAVITY;

        // 停机：速度接近 0 且已落地时，钉在原地不动（不下沉、不漂移），
        // 保证飞机停在生成位置，方便玩家右键骑乘。
        if (this.speed < 0.05F && this.onGround()) {
            this.setDeltaMovement(Vec3.ZERO);
            return;
        }

        this.setDeltaMovement(fx * this.speed, vy, fz * this.speed);
        this.move(MoverType.SELF, this.getDeltaMovement());
    }

    // —— 给客户端渲染读的取值 ——
    public float getRoll() {
        return this.entityData.get(DATA_ROLL);
    }

    public float getThrottle() {
        return this.entityData.get(DATA_THROTTLE);
    }

    // —— 存档保存 / 读取（必需，否则区块卸载会报错）——
    @Override
    protected void addAdditionalSaveData(ValueOutput tag) {
        tag.putFloat("throttle", this.entityData.get(DATA_THROTTLE));
        tag.putFloat("pitch", this.entityData.get(DATA_PITCH));
        tag.putFloat("roll", this.entityData.get(DATA_ROLL));
        tag.putFloat("speed", this.speed);
    }

    @Override
    protected void readAdditionalSaveData(ValueInput tag) {
        this.speed = tag.getFloatOr("speed", 0F);
        // entityData 的值由 SynchedEntityData 自己从存档恢复，这里不用手动设
    }

    private static float clamp(float v, float min, float max) {
        return v < min ? min : (v > max ? max : v);
    }
}
